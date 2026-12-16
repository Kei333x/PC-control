"""Actions of the "Optimization" tab: each action reads the current value (before), applies the change,
records everything in the journal and knows how to go back (Undo from the Journal).

Actions that touch HKLM, services, network adapters or the firewall require administrator rights:
several actions together go through a single UAC prompt.
"""
import ipaddress
import json
import os
import re

import journal
import runner
from winsafe import as_user, open_as_user, system_exe

HERE = os.path.dirname(os.path.abspath(__file__))

_PRELUDE = r"""
function PV($sub, $set) { $o = (powercfg /q SCHEME_CURRENT $sub $set 2>$null) -join "`n"; $m = [regex]::Matches($o, '0x([0-9a-fA-F]{8})'); if ($m.Count -ge 2) { [ordered]@{ ac = [Convert]::ToInt64($m[$m.Count - 2].Groups[1].Value, 16); dc = [Convert]::ToInt64($m[$m.Count - 1].Groups[1].Value, 16) } } }
function Native($exe, [string[]]$a) { $o = & $exe @a 2>&1; if ($LASTEXITCODE -ne 0) { throw "$exe $($a -join ' '): $o" } }
$ApprPath = @{ 'HKCU' = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run'; 'HKLM' = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run'; 'HKLM32' = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run32' }
$ApprFolder = @{ 'HKCU' = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder'; 'HKLM' = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder' }
function ApprKey($i) { if ($i.folder) { $ApprFolder[($i.scope -replace '32', '')] } else { $ApprPath[$i.scope] } }
function GetHex($k, $n) { $it = Get-Item -LiteralPath $k -ErrorAction SilentlyContinue; if ($it) { $b = $it.GetValue($n); if ($b -is [byte[]]) { return ($b | ForEach-Object { $_.ToString('x2') }) -join '' } }; $null }
function SetHex($k, $n, $hex) {
  if (-not (Test-Path -LiteralPath $k)) { New-Item -Path $k -Force | Out-Null }
  if (-not $hex) { Remove-ItemProperty -LiteralPath $k -Name $n -ErrorAction SilentlyContinue }
  else { $b = [byte[]]@(for ($j = 0; $j -lt $hex.Length; $j += 2) { [Convert]::ToByte($hex.Substring($j, 2), 16) }); Set-ItemProperty -LiteralPath $k -Name $n -Value $b -Type Binary }
}
function Confirm-Risk($what) {
  # Shown by the elevated script itself: the Journal is a file, its title could hide what the undo really does
  Add-Type -AssemblyName System.Windows.Forms
  $text = "PC-control is about to $what. This lowers the protection of this PC.`n`nContinue only if you asked for exactly this."
  if ([Windows.Forms.MessageBox]::Show($text, 'PC-control', 'YesNo', 'Warning', 'Button2', 'DefaultDesktopOnly') -ne 'Yes') { throw 'Cancelled: nothing was changed.' }
}
function RegGet($p, $n) { try { $v = (Get-ItemProperty -LiteralPath $p -Name $n -ErrorAction Stop).$n; [ordered]@{ exists = $true; value = $v } } catch { [ordered]@{ exists = $false; value = $null } } }
function RegSet($p, $n, $type, $v) { if (-not (Test-Path -LiteralPath $p)) { New-Item -Path $p -Force | Out-Null }; New-ItemProperty -LiteralPath $p -Name $n -PropertyType $type -Value $v -Force | Out-Null }
"""

# PowerShell code of each action: receives $P (parameters) and fills in $r (before, after, msg)
PS = {
    "power.plan": r"""
$s = (powercfg /getactivescheme) -join ' '; if ($s -match '([0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})') { $r.before = $matches[1] }
$r.overlay = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes' -ErrorAction SilentlyContinue).ActiveOverlayAcPowerScheme
Native powercfg @('/setactive', '381b4222-f694-41f0-9685-ff5bb260df2e')
try { powercfg /overlaysetactive ded574b5-45a0-4f42-8737-46345c09c238 2>$null | Out-Null } catch {}
$r.after = '381b4222-f694-41f0-9685-ff5bb260df2e'
""",
    "power.restore": r"""
Native powercfg @('/setactive', $P.scheme)
if ($P.overlay) { try { powercfg /overlaysetactive $P.overlay 2>$null | Out-Null } catch {} }
""",
    "power.settings": r"""
$b = @()
foreach ($i in @($P.items)) {
  $cur = PV $i.sub $i.set
  $b += [ordered]@{ sub = $i.sub; set = $i.set; ac = $cur.ac; dc = $(if ($null -ne $i.dc) { $cur.dc } else { $null }) }
  if ($null -ne $i.ac) { Native powercfg @('/setacvalueindex', 'SCHEME_CURRENT', $i.sub, $i.set, "$($i.ac)") }
  if ($null -ne $i.dc) { Native powercfg @('/setdcvalueindex', 'SCHEME_CURRENT', $i.sub, $i.set, "$($i.dc)") }
}
Native powercfg @('/setactive', 'SCHEME_CURRENT')
$r.before = $b; $r.after = $P.items
""",
    "reg.set": r"""
$b = @()
foreach ($i in @($P.items)) { $g = RegGet $i.path $i.name; $b += [ordered]@{ path = $i.path; name = $i.name; type = $i.type; exists = $g.exists; value = $g.value }; RegSet $i.path $i.name $i.type $i.value }
$r.before = $b
""",
    "reg.restore": r"""
foreach ($i in @($P.items)) {
  if ($i.name -eq 'EnableLUA' -and "$($i.value)" -ne '1') { Confirm-Risk 'turn off UAC, the Windows permission prompt' }
  if ($i.name -eq 'fDenyTSConnections' -and "$($i.value)" -ne '1') { Confirm-Risk 'allow Remote Desktop connections' }
}
foreach ($i in @($P.items)) { if ($i.exists) { RegSet $i.path $i.name $i.type $i.value } else { Remove-ItemProperty -LiteralPath $i.path -Name $i.name -ErrorAction SilentlyContinue } }
""",
    "startup.toggle": r"""
$k = ApprKey $P; $r.before = @([ordered]@{ scope = $P.scope; name = $P.name; folder = [bool]$P.folder; hex = (GetHex $k $P.name) })
if ($P.enable) { $hex = '020000000000000000000000' } else { $hex = '03000000' + ((([BitConverter]::GetBytes((Get-Date).ToFileTime())) | ForEach-Object { $_.ToString('x2') }) -join '') }
SetHex $k $P.name $hex; $r.after = $hex
""",
    "startup.orphans": r"""
$b = @(); foreach ($i in @($P.items)) { $k = ApprKey $i; $b += [ordered]@{ scope = $i.scope; name = $i.name; folder = [bool]$i.folder; hex = (GetHex $k $i.name) }; SetHex $k $i.name $null }
$r.before = $b
""",
    "startup.restore": r"""
foreach ($i in @($P.items)) { SetHex (ApprKey $i) $i.name $i.hex }
""",
    "svc.start": r"""
$s = Get-CimInstance Win32_Service -Filter "Name='$($P.name)'"; if (-not $s) { throw "Service $($P.name) not found" }
$r.before = [ordered]@{ start = $(if ($s.StartMode -eq 'Auto') { if ($s.DelayedAutoStart) { 'delayed-auto' } else { 'auto' } } elseif ($s.StartMode -eq 'Manual') { 'demand' } else { 'disabled' }); state = "$($s.State)" }
Native sc.exe @('config', $P.name, 'start=', $P.start)
if ($P.start -in 'auto', 'delayed-auto' -and -not ($P.state -eq 'Stopped')) { Start-Service -Name $P.name -ErrorAction SilentlyContinue }
if ($P.start -eq 'disabled' -or $P.state -eq 'Stopped') { Stop-Service -Name $P.name -Force -ErrorAction SilentlyContinue }
""",
    "nic.power": r"""
$b = [ordered]@{ kw = [ordered]@{}; allowOff = $null; pnpCap = $null }
foreach ($k in @($P.keywords)) {
  $pp = Get-NetAdapterAdvancedProperty -Name $P.name -RegistryKeyword $k -AllProperties -ErrorAction SilentlyContinue
  if ($pp) { $b.kw[$k] = "$($pp.RegistryValue)"; Set-NetAdapterAdvancedProperty -Name $P.name -RegistryKeyword $k -RegistryValue 0 -NoRestart }
}
$m = Get-CimInstance -Namespace root\wmi -ClassName MSPower_DeviceEnable | Where-Object { $_.InstanceName -like "$($P.pnp)*" } | Select-Object -First 1
if ($m) { $b.allowOff = [bool]$m.Enable; if ($m.Enable) { $m | Set-CimInstance -Property @{ Enable = $false } } }
if ($P.classKey) { $ck = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}\$($P.classKey)"; $b.pnpCap = RegGet $ck 'PnPCapabilities'; RegSet $ck 'PnPCapabilities' 'DWord' 24 }
Restart-NetAdapter -Name $P.name
$r.before = $b
""",
    "nic.restore": r"""
$b = $P.before
foreach ($k in $b.kw.PSObject.Properties) { Set-NetAdapterAdvancedProperty -Name $P.name -RegistryKeyword $k.Name -RegistryValue $k.Value -NoRestart }
if ($null -ne $b.allowOff) { Get-CimInstance -Namespace root\wmi -ClassName MSPower_DeviceEnable | Where-Object { $_.InstanceName -like "$($P.pnp)*" } | Select-Object -First 1 | Set-CimInstance -Property @{ Enable = [bool]$b.allowOff } }
if ($P.classKey -and $b.pnpCap) { $ck = "HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}\$($P.classKey)"; if ($b.pnpCap.exists) { RegSet $ck 'PnPCapabilities' 'DWord' $b.pnpCap.value } else { Remove-ItemProperty -LiteralPath $ck -Name 'PnPCapabilities' -ErrorAction SilentlyContinue } }
Restart-NetAdapter -Name $P.name
""",
    "dns.doh": r"""
$b = @()
foreach ($ip in @($P.servers)) { $k = "HKLM:\SYSTEM\CurrentControlSet\Services\Dnscache\InterfaceSpecificParameters\$($P.guid)\DohInterfaceSettings\Doh\$ip"; $g = RegGet $k 'DohFlags'; $b += [ordered]@{ path = $k; name = 'DohFlags'; type = 'QWord'; exists = $g.exists; value = $g.value }; RegSet $k 'DohFlags' 'QWord' 1 }
Clear-DnsClientCache; $r.before = $b
""",
    "fw.on": r"""
$r.before = @($P.profiles); Set-NetFirewallProfile -Profile @($P.profiles) -Enabled True
""",
    "fw.restore": r"""
Confirm-Risk "turn off the Windows firewall ($($P.profiles -join ', '))"
Set-NetFirewallProfile -Profile @($P.profiles) -Enabled False
""",
    "defender.rt": r"""
Set-MpPreference -DisableRealtimeMonitoring $false
""",
    "defender.rt.off": r"""
Confirm-Risk 'turn off the real-time protection of Microsoft Defender'
Set-MpPreference -DisableRealtimeMonitoring $true
""",
    "smb1.off": r"""
Disable-WindowsOptionalFeature -Online -FeatureName SMB1Protocol -NoRestart | Out-Null
""",
    "smb1.on": r"""
Confirm-Risk 'turn on SMB1, an old and insecure file sharing protocol'
Enable-WindowsOptionalFeature -Online -FeatureName SMB1Protocol -All -NoRestart | Out-Null
""",
}

# Journal title and inverse action
TITLES = {
    "power.plan": "Balanced power plan + Best performance",
    "power.settings": "Power saving settings",
    "reg.set": "Windows setting",
    "startup.toggle": "Startup program",
    "startup.orphans": "Removed orphaned startup entries",
    "svc.start": "Service startup type",
    "nic.power": "Network adapter power saving turned off",
    "dns.doh": "Encrypted DNS (DNS over HTTPS)",
    "fw.on": "Firewall turned back on",
    "defender.rt": "Defender real-time protection turned back on",
    "smb1.off": "SMB1 turned off",
    "wsl.config": "Created .wslconfig",
    "power.restore": "Previous power plan", "reg.restore": "Previous value of", "startup.restore": "Previous state of startup entries",
    "nic.restore": "Previous power saving of the network adapter", "fw.restore": "Firewall turned OFF",
    "defender.rt.off": "Defender real-time protection turned OFF", "smb1.on": "SMB1 turned ON", "wsl.restore": "Previous .wslconfig",
}


def _undo_spec(aid, params, res):
    b = res.get("before")
    if aid == "power.plan" and b:
        return {"action": "power.restore", "params": {"scheme": b, "overlay": res.get("overlay")}}
    if aid == "power.settings" and b:
        return {"action": "power.settings", "params": {"items": b if isinstance(b, list) else [b], "label": params.get("label", "")}}
    if aid in ("reg.set", "dns.doh") and b is not None:
        return {"action": "reg.restore", "params": {"items": b if isinstance(b, list) else [b]}}
    if aid in ("startup.toggle", "startup.orphans") and b is not None:
        return {"action": "startup.restore", "params": {"items": b if isinstance(b, list) else [b]}}
    if aid == "svc.start" and b:
        return {"action": "svc.start", "params": {"name": params["name"], "start": b["start"], "state": b.get("state")}}
    if aid == "nic.power" and b:
        return {"action": "nic.restore", "params": {"name": params["name"], "pnp": params["pnp"], "classKey": params.get("classKey"), "before": b}}
    if aid == "fw.on":
        return {"action": "fw.restore", "params": {"profiles": params.get("profiles") or []}}
    if aid == "defender.rt":
        return {"action": "defender.rt.off", "params": {}}
    if aid == "smb1.off":
        return {"action": "smb1.on", "params": {}}
    if aid == "wsl.config":
        return {"action": "wsl.restore", "params": {"content": res.get("before")}}
    return None


def needs_admin(aid, params):
    if aid in ("svc.start", "nic.power", "nic.restore", "dns.doh", "fw.on", "fw.restore", "defender.rt", "defender.rt.off", "smb1.off", "smb1.on"):
        return True
    if aid in ("reg.set", "reg.restore"):
        return any(str(i.get("path", "")).upper().startswith("HKLM") for i in params.get("items") or [])
    if aid in ("startup.toggle",):
        return params.get("scope") != "HKCU"
    if aid in ("startup.orphans", "startup.restore"):
        return any(i.get("scope") != "HKCU" for i in params.get("items") or [])
    return False


def describe(aid, params):
    t = TITLES.get(aid, aid)
    if aid == "reg.set" and params.get("label"):
        return f"{t}: {params['label']}"
    if aid == "power.settings" and params.get("label"):
        return f"{t}: {params['label']}"
    if aid == "startup.toggle":
        return f"{'Enabled' if params.get('enable') else 'Disabled'} at startup: {params.get('name')}"
    if aid == "svc.start":
        return f"Service {params.get('name')}: startup type {params.get('start')}"
    if aid == "reg.restore":
        return t + " " + ", ".join(f"{i.get('path')}\\{i.get('name')} = {i.get('value') if i.get('exists') else '(not set)'}" for i in params.get("items") or [])
    if aid == "startup.restore":
        return f"{t}: " + ", ".join(str(i.get("name")) for i in params.get("items") or [])
    if aid == "nic.power":
        return f"{t}: {params.get('name')}"
    return t


# ---------------------------------------------------------------- allowed values
# Closed lists: whatever asks for an action (the page, the PC check-up, an entry of the Journal, which is a file the
# user's programs can edit), only these settings can be touched, with or without administrator rights.

_CDM = r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager"
REG_ALLOWED = {(p.lower(), n.lower()) for p, n in [
    (r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power", "HiberbootEnabled"),
    (r"HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl", "CrashDumpEnabled"),
    (r"HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server", "fDenyTSConnections"),
    (r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection", "AllowTelemetry"),
    (r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\System", "PublishUserActivities"),
    (r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "EnableLUA"),
    (r"HKCU:\Software\Microsoft\GameBar", "AutoGameModeEnabled"),
    (r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled"),
    (r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Privacy", "TailoredExperiencesWithDiagnosticDataEnabled"),
    (_CDM, "SilentInstalledAppsEnabled"), (_CDM, "SubscribedContent-338388Enabled"),
    (_CDM, "SubscribedContent-338393Enabled"), (_CDM, "SubscribedContent-338389Enabled"),
    (r"HKCU:\SOFTWARE\Microsoft\Input\TIPC", "Enabled"),
    (r"HKCU:\SOFTWARE\Microsoft\Siuf\Rules", "NumberOfSIUFInPeriod"),
]}
POWER_ALLOWED = {("SUB_SLEEP", "STANDBYIDLE"), ("SUB_SLEEP", "HIBERNATEIDLE"), ("SUB_SLEEP", "HYBRIDSLEEP"), ("SUB_DISK", "DISKIDLE"),
                 ("SUB_PCIEXPRESS", "ASPM"), ("2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"),
                 ("19cbb8fa-5279-450e-9fac-8a3d5fedd0c1", "12bbebe6-58d6-4636-95bb-3217ef867c1a")}
SERVICES_ALLOWED = {"SysMain", "WSearch"}
_GUID = r"\{?[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\}?"
_DOH_KEY = re.compile(r"HKLM:\\SYSTEM\\CurrentControlSet\\Services\\Dnscache\\InterfaceSpecificParameters\\" + _GUID
                      + r"\\DohInterfaceSettings\\Doh\\([0-9a-fA-F.:]+)", re.I)


def _need(condition):
    if not condition:
        raise ValueError


def _matches(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _number(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value < 2 ** 64


def _plain_name(value):
    """PowerShell treats these characters as wildcards: a name with them could match other items."""
    return isinstance(value, str) and 0 < len(value) <= 260 and not re.search(r"[*?\[\]`\x00-\x1f]", value)


def _list(params, key="items"):
    items = params.get(key)
    _need(isinstance(items, list) and 0 < len(items) <= 500)
    return items


def _check_startup(i):
    _need(i.get("scope") in ("HKCU", "HKLM", "HKLM32") and _plain_name(i.get("name")))


def _check_nic(p):
    _need(_plain_name(p.get("name")) and _plain_name(p.get("pnp")))
    _need(not p.get("classKey") or _matches(r"\d{4}", p["classKey"]))


def _validate(aid, p):
    """Raises ValueError (or a type error) if the parameters go beyond what the PC check-up can propose."""
    _need(isinstance(p, dict))
    if aid == "power.restore":
        _need(_matches(_GUID, p.get("scheme")) and (not p.get("overlay") or _matches(_GUID, p["overlay"])))
    elif aid == "power.settings":
        for i in _list(p):
            _need((i.get("sub"), i.get("set")) in POWER_ALLOWED and all(i.get(k) is None or _number(i[k]) for k in ("ac", "dc")))
    elif aid == "reg.set":
        for i in _list(p):
            _need((i["path"].lower(), i["name"].lower()) in REG_ALLOWED and i.get("type") == "DWord" and _number(i.get("value")))
    elif aid == "reg.restore":
        for i in _list(p):
            doh = _DOH_KEY.fullmatch(i["path"])
            if doh:
                ipaddress.ip_address(doh.group(1))
                _need(i["name"] == "DohFlags")
            else:
                _need((i["path"].lower(), i["name"].lower()) in REG_ALLOWED)
            _need(i.get("type") in ("DWord", "QWord") and (not i.get("exists") or _number(i.get("value"))))
    elif aid == "startup.toggle":
        _check_startup(p)
    elif aid in ("startup.orphans", "startup.restore"):
        for i in _list(p):
            _check_startup(i)
            _need(not i.get("hex") or _matches(r"(?:[0-9a-f]{2}){1,64}", i["hex"]))
    elif aid == "svc.start":
        _need(p.get("name") in SERVICES_ALLOWED and p.get("start") in ("auto", "delayed-auto", "demand", "disabled"))
    elif aid == "nic.power":
        _check_nic(p)
        _need(isinstance(p.get("keywords"), list) and all(_matches(r"\*?\w{1,64}", k) for k in p["keywords"]))
    elif aid == "nic.restore":
        _check_nic(p)
        b = p["before"]
        _need(all(_matches(r"\*?\w{1,64}", k) and _matches(r"[\w.-]{0,64}", v) for k, v in (b.get("kw") or {}).items()))
        cap = b.get("pnpCap")
        _need(not cap or not cap.get("exists") or _number(cap.get("value")))
    elif aid == "dns.doh":
        _need(_matches(_GUID, p.get("guid")))
        for ip in _list(p, "servers"):
            _need(isinstance(ip, str) and "%" not in ip)
            ipaddress.ip_address(ip)
    elif aid in ("fw.on", "fw.restore"):
        _need(set(_list(p, "profiles")) <= {"Domain", "Private", "Public"})
    elif aid == "wsl.config":
        _need(_number(p.get("memory")) and 1 <= p["memory"] <= 4096)
    elif aid == "wsl.restore":
        _need(p.get("content") is None or isinstance(p["content"], str))
    else:
        _need(aid in ("power.plan", "defender.rt", "defender.rt.off", "smb1.off", "smb1.on"))


def allowed(aid, params):
    try:
        _validate(aid, params)
        return True
    except (ValueError, TypeError, KeyError, AttributeError):
        return False


# ---------------------------------------------------------------- actions in Python (no PowerShell)

def _wslconfig(params):
    path = os.path.join(os.path.expanduser("~"), ".wslconfig")
    before = None
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            before = f.read()
    mem = int(params.get("memory") or 8)
    content = f"[wsl2]\nmemory={mem}GB\nswap=4GB\n\n[experimental]\nautoMemoryReclaim=gradual\nsparseVhd=true\n"
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return {"ok": True, "before": before, "after": content, "msg": "Takes effect the next time WSL or Docker starts (or after “wsl --shutdown”)."}


def _wslrestore(params):
    path = os.path.join(os.path.expanduser("~"), ".wslconfig")
    if params.get("content") is None:
        if os.path.isfile(path):
            os.remove(path)
    else:
        with open(path, "w", encoding="utf-8") as f:
            f.write(params["content"])
    return {"ok": True}


def _in_user_folder(fn):
    def run(params):
        with as_user():
            return fn(params)
    return run


PY = {"wsl.config": _in_user_folder(_wslconfig), "wsl.restore": _in_user_folder(_wslrestore)}

# What the "Open" button can open: Windows pages only. Web addresses are normal links, opened by the browser itself.
OPEN_PAGES = re.compile(r"ms-settings:[a-z-]*|windowsdefender:(//[a-z]+)?")
OPEN_TOOLS = {"devmgmt.msc", "SystemPropertiesAdvanced.exe"}


def open_target(uri):
    if OPEN_PAGES.fullmatch(uri):
        open_as_user(uri)
    elif uri in OPEN_TOOLS:
        open_as_user(system_exe(uri))
    else:
        return False
    return True


# ---------------------------------------------------------------- execution

def _run_ps_batch(batch):
    """batch: list of (aid, params). A single PowerShell run (and at most one UAC prompt)."""
    admin = any(needs_admin(a, p) for a, p in batch)
    body = [_PRELUDE]
    for i, (aid, _) in enumerate(batch):
        body.append(f"$Results['a{i}'] = & {{ param($P) $r = [ordered]@{{ ok = $true; msg = '' }}; try {{ {PS[aid]} }} catch {{ $r.ok = $false; $r.msg = \"$_\" }}; $r }} $In.items[{i}]")
    res = runner.run("\n".join(body), {"items": [p for _, p in batch]}, admin=admin, timeout=1800)
    return [res.get(f"a{i}") or {"ok": False, "msg": "no result"} for i in range(len(batch))]


def run(items, record=True):
    """items: [{"id": ..., "params": {...}}]. Returns a list of outcomes {id, ok, msg, journal}."""
    known = [it for it in items if (it.get("id") in PS or it.get("id") in PY) and allowed(it["id"], it.get("params") or {})]
    if record:
        try:
            journal.check()
        except journal.JournalError as e:  # without the journal the change could not be undone
            return [{"id": it.get("id"), "ok": False, "msg": f"Nothing was changed. {e}", "journal": None} for it in items]
    out = []
    ps_batch = [(it["id"], it.get("params") or {}) for it in known if it["id"] in PS]
    try:
        ps_res = _run_ps_batch(ps_batch) if ps_batch else []
    except runner.RunError as e:
        msg = "Permission denied: administrator rights are required." if str(e) == "cancelled" else str(e)
        ps_res = [{"ok": False, "msg": msg} for _ in ps_batch]
    ps_iter = iter(ps_res)
    for it in known:
        aid, params = it["id"], it.get("params") or {}
        if aid in PY:
            try:
                res = PY[aid](params)
            except Exception as e:
                res = {"ok": False, "msg": str(e)}
        else:
            res = next(ps_iter)
        entry = None
        if record:
            entry = journal.add("action", describe(aid, params), res.get("msg") or "", before=res.get("before"), after=res.get("after"),
                                undo=_undo_spec(aid, params, res), ok=bool(res.get("ok")), message=res.get("msg") or "")
            if entry is None and res.get("ok"):
                res["msg"] = f"{describe(aid, params)}: applied, but not saved in the Journal, so it cannot be undone from there."
                if res.get("before") is not None:
                    res["msg"] += f" Previous value: {json.dumps(res['before'], ensure_ascii=False)}"
        out.append({"id": aid, "ok": bool(res.get("ok")), "msg": res.get("msg") or "", "journal": entry["id"] if entry else None})
    for it in items:
        if it not in known:
            out.append({"id": it.get("id"), "ok": False, "msg": "Action not allowed: these settings are not among those the monitor can change."})
    return out


def describe_undo(entry_id):
    """What the undo really does, from its content and not from the stored title."""
    try:
        e = journal.get(entry_id)
        return describe(e["undo"]["action"], e["undo"]["params"])
    except Exception:
        return "unknown"


def undo(entry_id):
    try:
        e = journal.get(entry_id)
    except journal.JournalError as err:
        return {"ok": False, "msg": str(err)}
    if not e or not e.get("undo") or e.get("undone"):
        return {"ok": False, "msg": "This entry cannot be undone (or has already been undone)."}
    spec = e["undo"]
    res = run([{"id": spec["action"], "params": spec["params"]}], record=False)[0]
    if res["ok"]:
        try:
            journal.mark_undone(entry_id, res.get("msg", ""))
        except journal.JournalError as err:
            res["msg"] = f"Change undone, but the Journal still shows it as active. {err}"
    return res
