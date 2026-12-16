"""PC check-up ("Optimization" tab): reads the configuration without changing it and produces a list of items
with a status (ok / info / warn / bad), an explanation and, where it makes sense, actions to fix them (see actions.py).

It works without administrator rights: the few settings it cannot read are reported as such.
Groups: Power, Startup, System, Network, Privacy, Security, Drivers and BIOS.
"""
import hashlib
import json
import os
import threading
import time

import runner

GUID_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
GUID_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
GUID_ULTIMATE_PREFIX = "e9a42b02"  # the original "Ultimate Performance" plan; copies have random GUIDs
USB_SUB, USB_SET = "2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"
WIFI_SUB, WIFI_SET = "19cbb8fa-5279-450e-9fac-8a3d5fedd0c1", "12bbebe6-58d6-4636-95bb-3217ef867c1a"

GROUPS = ["Power", "Startup", "System", "Network", "Privacy", "Security", "Drivers and BIOS"]

# ---------------------------------------------------------------- data collection (PowerShell, read-only)

_PS_GATHER = r"""
$ErrorActionPreference = 'SilentlyContinue'
function RegV($p, $n) { try { (Get-ItemProperty -LiteralPath $p -Name $n -ErrorAction Stop).$n } catch { $null } }
function PV($sub, $set) {
  $o = (powercfg /q SCHEME_CURRENT $sub $set 2>$null) -join "`n"
  $m = [regex]::Matches($o, '0x([0-9a-fA-F]{8})')
  if ($m.Count -ge 2) { @{ ac = [Convert]::ToInt64($m[$m.Count - 2].Groups[1].Value, 16); dc = [Convert]::ToInt64($m[$m.Count - 1].Groups[1].Value, 16) } } else { $null }
}
function ExeOf($cmd) {
  $c = [Environment]::ExpandEnvironmentVariables("$cmd").Trim()
  if ($c -match '^"([^"]+)"') { return $matches[1] }
  if ($c -match '^(.+?\.(exe|cmd|bat|com))(\s|$)') { return $matches[1] }
  ($c -split '\s+')[0]
}
$R = [ordered]@{}
$os = Get-CimInstance Win32_OperatingSystem
$cs = Get-CimInstance Win32_ComputerSystem
$R.ramGB = [math]::Round($cs.TotalPhysicalMemory / 1GB)
$R.battery = [bool](Get-CimInstance Win32_Battery)
$R.uptimeDays = [math]::Round(((Get-Date) - $os.LastBootUpTime).TotalDays, 1)
$R.build = "$($os.BuildNumber).$(RegV 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' 'UBR')"
$R.osCaption = $os.Caption

# --- power
$scheme = (powercfg /getactivescheme) -join ' '
$R.scheme = @{ guid = $(if ($scheme -match '([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})') { $matches[1].ToLower() }); name = ($scheme -replace '^.*\(', '' -replace '\)\s*$', '') }
$R.overlay = RegV 'HKLM:\SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes' 'ActiveOverlayAcPowerScheme'
$R.power = [ordered]@{
  sleep = (PV 'SUB_SLEEP' 'STANDBYIDLE'); hibernate = (PV 'SUB_SLEEP' 'HIBERNATEIDLE'); hybrid = (PV 'SUB_SLEEP' 'HYBRIDSLEEP')
  disk = (PV 'SUB_DISK' 'DISKIDLE'); usb = (PV '__USB_SUB__' '__USB_SET__'); aspm = (PV 'SUB_PCIEXPRESS' 'ASPM')
  wifi = (PV '__WIFI_SUB__' '__WIFI_SET__'); minproc = (PV 'SUB_PROCESSOR' 'PROCTHROTTLEMIN')
}
$R.hiberboot = RegV 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' 'HiberbootEnabled'
$R.hibernateEnabled = RegV 'HKLM:\SYSTEM\CurrentControlSet\Control\Power' 'HibernateEnabled'

# --- startup
$st = @()
$scopes = @(
  @{ s = 'HKCU'; run = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'; ap = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run' },
  @{ s = 'HKLM'; run = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Run'; ap = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run' },
  @{ s = 'HKLM32'; run = 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Run'; ap = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run32' }
)
foreach ($sc in $scopes) {
  $run = @{}; $apr = @{}
  $k = Get-Item -LiteralPath $sc.run; if ($k) { foreach ($n in $k.GetValueNames()) { if ($n) { $run[$n] = "$($k.GetValue($n))" } } }
  $k = Get-Item -LiteralPath $sc.ap; if ($k) { foreach ($n in $k.GetValueNames()) { if ($n) { $b = $k.GetValue($n); if ($b -is [byte[]]) { $apr[$n] = ($b | ForEach-Object { $_.ToString('x2') }) -join '' } } } }
  foreach ($n in (@($run.Keys) + @($apr.Keys) | Select-Object -Unique)) {
    $cmd = $run[$n]; $exe = if ($cmd) { ExeOf $cmd } else { '' }
    $hex = $apr[$n]
    $st += [ordered]@{ scope = $sc.s; name = $n; command = $cmd; exe = $exe; exeExists = [bool]($exe -and (Test-Path -LiteralPath $exe)); approved = $hex; enabled = (-not $hex -or ([Convert]::ToInt32($hex.Substring(0, 2), 16) % 2 -eq 0)); folder = $false }
  }
}
$sh = New-Object -ComObject WScript.Shell
foreach ($f in @(@{ s = 'HKCU'; d = [Environment]::GetFolderPath('Startup'); ap = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder' }, @{ s = 'HKLM'; d = [Environment]::GetFolderPath('CommonStartup'); ap = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\StartupFolder' })) {
  $k = Get-Item -LiteralPath $f.ap
  foreach ($it in @(Get-ChildItem -LiteralPath $f.d -File | Where-Object { $_.Name -ne 'desktop.ini' })) {
    $tgt = $it.FullName; if ($it.Extension -eq '.lnk') { try { $tgt = $sh.CreateShortcut($it.FullName).TargetPath } catch {} }
    $b = if ($k) { $k.GetValue($it.Name) } else { $null }; $hex = if ($b -is [byte[]]) { ($b | ForEach-Object { $_.ToString('x2') }) -join '' } else { $null }
    $st += [ordered]@{ scope = $f.s; name = $it.Name; command = $tgt; exe = $tgt; exeExists = [bool]($tgt -and (Test-Path -LiteralPath $tgt)); approved = $hex; enabled = (-not $hex -or ([Convert]::ToInt32($hex.Substring(0, 2), 16) % 2 -eq 0)); folder = $true }
  }
}
$sig = @{}
foreach ($s in $st) {
  if ($s.exeExists -and $s.exe -match '\.exe$' -and -not $sig.ContainsKey($s.exe)) { $sig[$s.exe] = "$((Get-AuthenticodeSignature -LiteralPath $s.exe).Status)" }
  $s.signature = if ($s.exe) { $sig[$s.exe] } else { $null }
}
$R.startup = $st
$R.pendingReboot = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')

# --- system
$R.services = @{}
foreach ($n in 'SysMain', 'WSearch', 'DiagTrack', 'wuauserv') { $s = Get-CimInstance Win32_Service -Filter "Name='$n'"; if ($s) { $R.services[$n] = @{ start = $s.StartMode; delayed = [bool]$s.DelayedAutoStart; state = $s.State } } }
$R.pagefile = @(Get-CimInstance Win32_PageFileUsage | ForEach-Object { $_.Name })
$R.autoPagefile = $cs.AutomaticManagedPagefile
$R.crashDump = RegV 'HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl' 'CrashDumpEnabled'
$v = Get-Volume -DriveLetter $env:SystemDrive[0]
$R.sysDisk = @{ free = $v.SizeRemaining; size = $v.Size }
$R.insider = RegV 'HKLM:\SOFTWARE\Microsoft\WindowsSelfHost\Applicability' 'BranchName'
$R.wsl = @{ installed = [bool](Get-Command wsl.exe -ErrorAction SilentlyContinue) -and (Test-Path "$env:windir\System32\wsl.exe"); config = (Test-Path (Join-Path $env:USERPROFILE '.wslconfig')); service = [bool](Get-Service WSLService, LxssManager -ErrorAction SilentlyContinue | Where-Object Status -eq 'Running') }
$R.gameMode = RegV 'HKCU:\Software\Microsoft\GameBar' 'AutoGameModeEnabled'
$R.hags = RegV 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers' 'HwSchMode'
$R.storageSense = RegV 'HKCU:\Software\Microsoft\Windows\CurrentVersion\StorageSense\Parameters\StoragePolicy' '01'

# --- network
$nics = @()
$cls = 'HKLM:\SYSTEM\CurrentControlSet\Control\Class\{4d36e972-e325-11ce-bfc1-08002be10318}'
$classKeys = @(Get-ChildItem -LiteralPath $cls | ForEach-Object { $p = Get-ItemProperty -LiteralPath $_.PSPath; [pscustomobject]@{ Key = $_.PSChildName; Guid = "$($p.NetCfgInstanceId)"; PnpCap = $p.PnPCapabilities } })
$msp = @(Get-CimInstance -Namespace root\wmi -ClassName MSPower_DeviceEnable)
$doh = @(Get-DnsClientDohServerAddress | ForEach-Object { $_.ServerAddress })
foreach ($a in @(Get-NetAdapter -Physical | Where-Object Status -eq 'Up')) {
  $props = @(Get-NetAdapterAdvancedProperty -Name $a.Name -AllProperties | Where-Object { $_.RegistryKeyword -in '*EEE', 'EEE', 'AdvancedEEE', 'EnableGreenEthernet', 'GreenEthernet', 'PowerSavingMode', 'ULPMode' } | ForEach-Object { @{ kw = $_.RegistryKeyword; value = "$($_.RegistryValue)"; display = "$($_.DisplayValue)"; name = $(if ($_.DisplayName) { $_.DisplayName } else { $_.RegistryKeyword }) } })
  $ck = $classKeys | Where-Object { $_.Guid -eq "$($a.InterfaceGuid)" } | Select-Object -First 1
  $pm = $msp | Where-Object { $_.InstanceName -like "$($a.PnPDeviceID)*" } | Select-Object -First 1
  $dns = @((Get-DnsClientServerAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4).ServerAddresses)
  $dohFlags = @{}
  foreach ($ip in $dns) { $dohFlags[$ip] = RegV "HKLM:\SYSTEM\CurrentControlSet\Services\Dnscache\InterfaceSpecificParameters\$($a.InterfaceGuid)\DohInterfaceSettings\Doh\$ip" 'DohFlags' }
  $nics += [ordered]@{ name = $a.Name; desc = $a.InterfaceDescription; speed = "$($a.LinkSpeed)"; bps = $a.ReceiveLinkSpeed; guid = "$($a.InterfaceGuid)"; pnp = $a.PnPDeviceID; media = "$($a.MediaType)"; wifi = ($a.PhysicalMediaType -match '802\.11' -or $a.InterfaceDescription -match 'Wi-?Fi|Wireless|WLAN|802\.11'); props = $props; classKey = $(if ($ck) { $ck.Key }); pnpCap = $(if ($ck) { $ck.PnpCap }); allowOff = $(if ($pm) { [bool]$pm.Enable } else { $null }); dns = $dns; doh = $dohFlags; dohKnown = @($dns | Where-Object { $_ -in $doh }) }
}
$R.nics = $nics

# --- privacy
$priv = [ordered]@{}
foreach ($p in @(
  @('telemetryPolicy', 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection', 'AllowTelemetry'),
  @('telemetry', 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\DataCollection', 'AllowTelemetry'),
  @('adId', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\AdvertisingInfo', 'Enabled'),
  @('tailored', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Privacy', 'TailoredExperiencesWithDiagnosticDataEnabled'),
  @('silentApps', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager', 'SilentInstalledAppsEnabled'),
  @('startSuggest', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager', 'SubscribedContent-338388Enabled'),
  @('settingsSuggest', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager', 'SubscribedContent-338393Enabled'),
  @('tipsSuggest', 'HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager', 'SubscribedContent-338389Enabled'),
  @('activityPolicy', 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\System', 'PublishUserActivities'),
  @('inking', 'HKCU:\SOFTWARE\Microsoft\Input\TIPC', 'Enabled'),
  @('feedback', 'HKCU:\SOFTWARE\Microsoft\Siuf\Rules', 'NumberOfSIUFInPeriod'),
  @('recallPolicy', 'HKCU:\SOFTWARE\Policies\Microsoft\Windows\WindowsAI', 'DisableAIDataAnalysis'))) { $priv[$p[0]] = RegV $p[1] $p[2] }
$R.privacy = $priv

# --- security
$sec = [ordered]@{}
try { $m = Get-MpComputerStatus -ErrorAction Stop; $sec.defender = @{ rt = $m.RealTimeProtectionEnabled; tamper = $m.IsTamperProtected; sigAge = $m.AntivirusSignatureAge; enabled = $m.AntivirusEnabled; am = $m.AMServiceEnabled } } catch { $sec.defender = $null }
$sec.av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct | ForEach-Object { @{ name = $_.displayName; state = $_.productState } })
$sec.firewall = @(Get-NetFirewallProfile | ForEach-Object { @{ name = "$($_.Name)"; on = [bool]($_.Enabled -eq 1 -or "$($_.Enabled)" -eq 'True') } })
$sec.secureBoot = RegV 'HKLM:\SYSTEM\CurrentControlSet\Control\SecureBoot\State' 'UEFISecureBootEnabled'
$dg = Get-CimInstance -Namespace root\Microsoft\Windows\DeviceGuard -ClassName Win32_DeviceGuard
$sec.vbs = $(if ($dg) { [int]$dg.VirtualizationBasedSecurityStatus }); $sec.hvci = $(if ($dg) { @($dg.SecurityServicesRunning) -contains 2 })
$tpm = Get-PnpDevice -Class SecurityDevices -PresentOnly | Where-Object FriendlyName -match 'Trusted Platform|TPM' | Select-Object -First 1
$sec.tpm = $(if ($tpm) { @{ name = $tpm.FriendlyName; ok = ($tpm.Status -eq 'OK') } })
$sec.uac = RegV 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System' 'EnableLUA'
$sec.rdpDeny = RegV 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' 'fDenyTSConnections'
$sec.smb1Server = RegV 'HKLM:\SYSTEM\CurrentControlSet\Services\LanmanServer\Parameters' 'SMB1'
$sec.smb1Client = RegV 'HKLM:\SYSTEM\CurrentControlSet\Services\mrxsmb10' 'Start'
$keys = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*', 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*'
$remote = 'AnyDesk|TeamViewer|RustDesk|Parsec|Splashtop|UltraViewer|Chrome Remote Desktop|RealVNC|TightVNC|UltraVNC|LogMeIn|Supremo|Radmin|ScreenConnect|ConnectWise|Zoho Assist|NoMachine|Ammyy|DWService|MeshAgent|Atera|NinjaRMM|NinjaOne|GoTo Resolve'
$sec.remoteApps = @(Get-ItemProperty $keys | Where-Object { $_.DisplayName -match $remote } | ForEach-Object { $_.DisplayName } | Select-Object -Unique)
$sec.remoteServices = @(Get-CimInstance Win32_Service | Where-Object { "$($_.Name) $($_.DisplayName)" -match $remote } | ForEach-Object { @{ name = $_.DisplayName; start = $_.StartMode; state = $_.State } })
$R.security = $sec

# --- drivers and BIOS
$bios = Get-CimInstance Win32_BIOS; $bb = Get-CimInstance Win32_BaseBoard
$R.bios = @{ vendor = $bios.Manufacturer; version = $bios.SMBIOSBIOSVersion; date = $(if ($bios.ReleaseDate) { $bios.ReleaseDate.ToString('yyyy-MM-dd') }); board = "$($bb.Manufacturer) $($bb.Product)"; model = "$($cs.Manufacturer) $($cs.Model)" }
$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1
$mc = $null; $raw = RegV 'HKLM:\HARDWARE\DESCRIPTION\System\CentralProcessor\0' 'Update Revision'
if ($raw -and $raw.Length -ge 4) { $lo = [BitConverter]::ToUInt32($raw, 0); $hi = if ($raw.Length -ge 8) { [BitConverter]::ToUInt32($raw, 4) } else { 0 }; $mc = if ($hi) { $hi } else { $lo } }
$R.cpu = @{ name = "$($cpu.Name)".Trim(); vendor = $cpu.Manufacturer; microcode = $mc }
$R.gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { @{ name = $_.Name; version = $_.DriverVersion; date = $(if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') }); pnp = $_.PNPDeviceID } })
$drvDev = @(Get-PnpDevice -PresentOnly -Class Net, MEDIA, System | Where-Object { $_.InstanceId -like 'PCI\*' -or $_.Class -ne 'System' })
$drvProps = @{}
if ($drvDev) { Get-PnpDeviceProperty -InstanceId @($drvDev | ForEach-Object InstanceId) -KeyName DEVPKEY_Device_DriverDate, DEVPKEY_Device_DriverVersion, DEVPKEY_Device_DriverProvider | ForEach-Object { if (-not $drvProps[$_.InstanceId]) { $drvProps[$_.InstanceId] = @{} }; $drvProps[$_.InstanceId][$_.KeyName] = $_.Data } }
$R.drivers = @($drvDev | ForEach-Object {
  $p = $drvProps[$_.InstanceId]
  if ($p -and $p['DEVPKEY_Device_DriverProvider'] -and $p['DEVPKEY_Device_DriverProvider'] -notmatch '^Microsoft') { @{ name = $_.FriendlyName; cls = "$($_.Class)"; provider = $p['DEVPKEY_Device_DriverProvider']; version = $p['DEVPKEY_Device_DriverVersion']; date = $(if ($p['DEVPKEY_Device_DriverDate']) { ([datetime]$p['DEVPKEY_Device_DriverDate']).ToString('yyyy-MM-dd') }) } }
} | Where-Object { $_ })
$R.problemDevices = @(Get-CimInstance Win32_PnPEntity | Where-Object { $_.ConfigManagerErrorCode -and $_.ConfigManagerErrorCode -ne 0 } | ForEach-Object { @{ name = $_.Name; code = $_.ConfigManagerErrorCode } })
$Results['data'] = $R
""".replace("__USB_SUB__", USB_SUB).replace("__USB_SET__", USB_SET).replace("__WIFI_SUB__", WIFI_SUB).replace("__WIFI_SET__", WIFI_SET)


# ---------------------------------------------------------------- evaluation

def _uid(aid, params):
    """Code the page sends back to apply an action. Same action, same code: it survives a refresh of the check-up."""
    return hashlib.sha256(json.dumps([aid, params], sort_keys=True).encode("utf-8")).hexdigest()[:24]


def _act(aid, label, params=None, admin=False, confirm="", recommended=True):
    return {"uid": _uid(aid, params or {}), "id": aid, "label": label, "params": params or {}, "admin": admin, "confirm": confirm, "recommended": recommended}


def _item(group, key, title, status, value, why, actions=None, links=None):
    return {"group": group, "key": key, "title": title, "status": status, "value": value, "why": why,
            "actions": actions or [], "links": links or []}


def _secs(v):
    if v is None:
        return "?"
    if v == 0:
        return "never"
    return f"{v // 60} min" if v >= 60 else f"{v} s"


def _power_items(R):
    out, G = [], "Power"
    laptop = R.get("battery")
    sch = R.get("scheme") or {}
    guid = (sch.get("guid") or "").lower()
    name = sch.get("name") or guid
    if guid == GUID_BALANCED:
        out.append(_item(G, "plan", "Power plan", "ok", name,
                         "Balanced is the plan recommended by Microsoft and by Intel/AMD for modern CPUs: the CPU ramps up to full speed in a few milliseconds when needed and uses less power and runs cooler at idle."))
    else:
        perf = guid == GUID_HIGH or guid.startswith(GUID_ULTIMATE_PREFIX) or "eccellent" in name.lower() or "ultimate" in name.lower() or "elevat" in name.lower() or "high" in name.lower()
        out.append(_item(G, "plan", "Power plan", "warn" if perf else "info", name,
                         "On modern CPUs (especially hybrid Intel chips with P-cores and E-cores) the \"High performance\" and \"Ultimate Performance\" plans no longer give measurable extra FPS but keep the CPU at maximum all the time: more power use and heat. With Balanced + the \"Best performance\" power mode, Windows assigns cores better.",
                         [_act("power.plan", "Switch to Balanced + Best performance")]))
    pw = R.get("power") or {}

    def pv(k, side="ac"):
        v = pw.get(k)
        return v.get(side) if v else None

    # Sleep: on a desktop it is a personal choice; on a laptop it is only changed while plugged in
    s_ac, s_dc = pv("sleep"), pv("sleep", "dc")
    items = [{"sub": "SUB_SLEEP", "set": "STANDBYIDLE", "ac": 0, "dc": None if laptop else 0},
             {"sub": "SUB_SLEEP", "set": "HIBERNATEIDLE", "ac": 0, "dc": None if laptop else 0},
             {"sub": "SUB_SLEEP", "set": "HYBRIDSLEEP", "ac": 0, "dc": None if laptop else 0}]
    out.append(_item(G, "sleep", "Automatic sleep", "ok" if s_ac == 0 else "info",
                     ("never" if s_ac == 0 else f"after {_secs(s_ac)}") + " (plugged in)" + ("" if not laptop else f", {_secs(s_dc)} on battery"),
                     "A personal choice. If the PC has to stay on all the time (downloads, server, remote access), sleep should be turned off; otherwise it saves energy." + (" On a laptop it is only changed while plugged in." if laptop else ""),
                     [] if s_ac == 0 else [_act("power.settings", "Never go to sleep", {"items": items, "label": "sleep"}, recommended=False)]))
    d = pv("disk")
    out.append(_item(G, "disk", "Turn off hard disks", "ok" if d == 0 else "info", "never" if d == 0 else f"after {_secs(d)}",
                     "Spinning down mechanical disks when idle saves a few watts but causes waits of a few seconds on wake-up and, on HDDs used for storage, frequent spin-up cycles. It has no effect on SSDs.",
                     [] if d == 0 else [_act("power.settings", "Never turn off the disks", {"items": [{"sub": "SUB_DISK", "set": "DISKIDLE", "ac": 0, "dc": None if laptop else 0}], "label": "disks"}, recommended=not laptop)]))
    u = pv("usb")
    if u is not None:
        out.append(_item(G, "usb", "USB selective suspend", "ok" if u == 0 else ("info" if laptop else "warn"), "off" if u == 0 else "on",
                         "Pauses idle USB ports. On a desktop the saving is negligible and it can cause devices to disconnect (sound cards, controllers, dongles, coolers with a display).",
                         [] if u == 0 else [_act("power.settings", "Turn off USB selective suspend", {"items": [{"sub": USB_SUB, "set": USB_SET, "ac": 0, "dc": None if laptop else 0}], "label": "USB"}, recommended=not laptop)]))
    a = pv("aspm")
    if a is not None:
        out.append(_item(G, "aspm", "PCIe Link State Power Management (ASPM)", "ok" if a == 0 else "info", ["off", "moderate power savings", "maximum power savings"][a] if a in (0, 1, 2) else a,
                         "Lowers the power use of PCIe links (graphics card, NVMe SSD) at idle. On a desktop it saves a few watts and can add latency or, rarely, make the graphics card unstable.",
                         [] if a == 0 else [_act("power.settings", "Turn off PCIe power saving", {"items": [{"sub": "SUB_PCIEXPRESS", "set": "ASPM", "ac": 0, "dc": None if laptop else 0}], "label": "PCIe"}, recommended=not laptop)]))
    w = pv("wifi")
    if w is not None and any(n.get("wifi") for n in R.get("nics") or []) or (w is not None and laptop):
        out.append(_item(G, "wifi", "Wi-Fi power saving", "ok" if w == 0 else "info", "maximum performance" if w == 0 else f"level {w}",
                         "With power saving on, the Wi-Fi adapter can add latency and drop packets in games and calls.",
                         [] if w == 0 else [_act("power.settings", "Wi-Fi at maximum performance", {"items": [{"sub": WIFI_SUB, "set": WIFI_SET, "ac": 0, "dc": None if laptop else 0}], "label": "Wi-Fi"}, recommended=not laptop)]))
    hb = R.get("hiberboot")
    if hb == 1:
        out.append(_item(G, "fastboot", "Fast Startup", "info", "on",
                     "Fast Startup does not really shut down the kernel: drivers and updates can stay in a \"dirty\" state until the next restart, and it causes problems with dual boot. With an SSD the gain is only a few seconds.",
                     [_act("reg.set", "Turn off Fast Startup", {"label": "Fast Startup", "items": [{"path": r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power", "name": "HiberbootEnabled", "type": "DWord", "value": 0}]}, admin=True, recommended=False)]))
    return out


def _startup_items(R):
    out, G = [], "Startup"
    st = R.get("startup") or []
    enabled = [s for s in st if s.get("enabled") and (s.get("command") or s.get("folder"))]
    orphans = [s for s in st if not s.get("command") and not s.get("folder")]
    broken = [s for s in st if s.get("command") and not s.get("exeExists") and s.get("enabled")]
    unsigned = [s for s in st if s.get("enabled") and s.get("signature") in ("NotSigned", "HashMismatch", "NotTrusted")]
    out.append(_item(G, "count", "Startup programs", "ok" if len(enabled) <= 8 else "info", f"{len(enabled)} enabled of {len(st) - len(orphans)}",
                     "Every startup program makes the PC slower to start and stays in memory. Turn off the ones you do not need right away (you can always open them by hand): the full list, with a switch, is below.",
                     links=[{"label": "Open Windows startup settings", "uri": "ms-settings:startupapps"}]))
    if orphans:
        out.append(_item(G, "orphans", "Orphaned entries", "info", f"{len(orphans)}: " + ", ".join(o["name"] for o in orphans[:6]),
                         "Uninstalled programs that left their entry in the Task Manager startup list. They do nothing but add clutter.",
                         [_act("startup.orphans", "Remove the orphaned entries", {"items": [{"scope": o["scope"], "name": o["name"], "folder": False} for o in orphans]},
                               admin=any(o["scope"] != "HKCU" for o in orphans))]))
    if broken:
        out.append(_item(G, "broken", "Startup entries for missing programs", "warn", ", ".join(b["name"] for b in broken[:6]),
                         "These entries launch a file that no longer exists: Windows tries to run them at every sign-in, for nothing.",
                         [_act("startup.toggle", f"Disable “{b['name']}” at startup", {"scope": b["scope"], "name": b["name"], "folder": b.get("folder", False), "enable": False},
                               admin=b["scope"] != "HKCU") for b in broken[:6]]))
    if unsigned:
        out.append(_item(G, "unsigned", "Startup programs without a digital signature", "warn", ", ".join(u["name"] for u in unsigned[:6]),
                         "There is no way to verify who made them. If you do not recognize them, search for the name online and consider turning them off: a lot of malware installs itself right here. If they are your own or well-known programs, ignore the warning."))
    if R.get("pendingReboot"):
        out.append(_item(G, "reboot", "Restart pending", "warn", "yes",
                         "Windows Update or an installation is waiting for a restart: until you restart, updates and drivers stay half-applied.",
                         links=[{"label": "Open Windows Update", "uri": "ms-settings:windowsupdate"}]))
    up = R.get("uptimeDays") or 0
    if up >= 7:
        out.append(_item(G, "uptime", "PC has been on for a long time", "info", f"{up:.0f} days",
                         "Restarting now and then frees memory leaked by drivers, applies updates and ends stuck processes."))
    return out


def _system_items(R):
    out, G = [], "System"
    sv = R.get("services") or {}
    sm = sv.get("SysMain")
    if sm:
        off = sm["start"] == "Disabled"
        out.append(_item(G, "sysmain", "SysMain (app preloading)", "warn" if off else "ok", "disabled" if off else sm["start"],
                         "Preloads the programs you use often into memory so they open faster. Turning it off was advice from the days of mechanical disks: with an SSD and plenty of RAM it is better to keep it on.",
                         [_act("svc.start", "Turn SysMain back on", {"name": "SysMain", "start": "auto"}, admin=True)] if off else []))
    ws = sv.get("WSearch")
    if ws:
        off = ws["start"] == "Disabled"
        out.append(_item(G, "wsearch", "Windows Search (indexing)", "info" if off else "ok", "disabled" if off else ("automatic (delayed start)" if ws.get("delayed") else ws["start"]),
                         "Makes searches in the Start menu, File Explorer and Outlook instant. With a delayed start it does not slow down startup. You can limit it to user folders in Settings > Privacy & security > Searching Windows.",
                         [_act("svc.start", "Turn Windows Search back on (delayed start)", {"name": "WSearch", "start": "delayed-auto"}, admin=True, recommended=False)] if off else []))
    if not R.get("pagefile"):
        out.append(_item(G, "pagefile", "Paging file", "bad", "none",
                         "Without a paging file some programs fail when memory fills up and Windows cannot save blue screen dumps. It does not improve performance even with plenty of RAM.",
                         links=[{"label": "Open Advanced system settings", "uri": "SystemPropertiesAdvanced.exe"}]))
    else:
        out.append(_item(G, "pagefile", "Paging file", "ok", ", ".join(R["pagefile"]) + (" (system managed)" if R.get("autoPagefile") else ""), "Present."))
    cd = R.get("crashDump")
    if cd == 0:
        out.append(_item(G, "dump", "Blue screen dumps", "warn", "turned off",
                         "Windows does not save information about blue screens: Crash Analyzer will not be able to tell you which driver causes them.",
                         [_act("reg.set", "Turn on automatic dumps", {"label": "automatic dump", "items": [{"path": r"HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl", "name": "CrashDumpEnabled", "type": "DWord", "value": 7}]}, admin=True)]))
    sd = R.get("sysDisk") or {}
    if sd.get("size"):
        pct = 100 * (1 - sd["free"] / sd["size"])
        out.append(_item(G, "space", "Space on the system drive", "bad" if pct >= 95 else "warn" if pct >= 85 else "ok",
                         f"{sd['free'] / 2**30:.0f} GB free ({pct:.0f}% used)",
                         "Above 85-90% full, Windows struggles to update and SSDs slow down. Guided cleanup shows what can be freed safely."))
    if R.get("insider"):
        out.append(_item(G, "insider", "Preview build (Windows Insider)", "info", f"{R['insider']} · build {R.get('build')}",
                         "Insider builds can contain bugs and debug code. For an everyday PC a stable release is more predictable; leaving the program usually requires a reinstall.",
                         links=[{"label": "Open Windows Insider Program", "uri": "ms-settings:windowsinsider"}]))
    wsl = R.get("wsl") or {}
    if wsl.get("installed") and not wsl.get("config") and (R.get("ramGB") or 0) >= 12:
        mem = max(4, round((R.get("ramGB") or 16) / 4))
        out.append(_item(G, "wslconfig", "WSL / Docker limits", "info", "no .wslconfig",
                         f"Without a configuration, WSL and Docker can take up to half of the RAM ({(R.get('ramGB') or 0) // 2} GB) and all the cores. A {mem} GB limit with gradual memory release avoids slowdowns while you play or work.",
                         [_act("wsl.config", f"Create .wslconfig ({mem} GB, memory release)", {"memory": mem})]))
    gm = R.get("gameMode")
    if gm == 0:
        out.append(_item(G, "gamemode", "Windows Game Mode", "info", "off",
                         "Gives priority to the game in the foreground and holds back update installations and notifications while you play.",
                         [_act("reg.set", "Turn on Game Mode", {"label": "Game Mode", "items": [{"path": r"HKCU:\Software\Microsoft\GameBar", "name": "AutoGameModeEnabled", "type": "DWord", "value": 1}]})]))
    hags = R.get("hags")
    if hags is not None:
        out.append(_item(G, "hags", "Hardware-accelerated GPU scheduling", "ok" if hags == 2 else "info", "on" if hags == 2 else "off",
                         "Reduces latency and is needed for frame generation (DLSS 3/4, FSR 3) on recent cards. You change it in Settings > System > Display > Graphics, and it requires a restart.",
                         links=[{"label": "Open graphics settings", "uri": "ms-settings:display-advancedgraphics"}]))
    return out


def _network_items(R):
    out, G = [], "Network"
    for n in R.get("nics") or []:
        title = f"{n['name']} · {n['desc']}"
        if "2.5G" in n["desc"].upper().replace(" ", "") or "2,5G" in n["desc"]:
            if n.get("bps") and n["bps"] < 2_000_000_000:
                out.append(_item(G, f"speed-{n['guid']}", f"{n['name']}: link below the adapter speed", "info", f"{n['speed']} on a 2.5 Gbit/s adapter",
                                 "It only matters if your internet connection or home network is faster than 1 Gbit/s. Causes: a 1 Gbit/s router or switch port, or an old cable (you need at least Cat5e, preferably Cat6)."))
        active = [p for p in n.get("props") or [] if p["value"] not in ("0", "")]
        off_allowed = n.get("allowOff")
        pnpcap = n.get("pnpCap")
        needs = bool(active) or (off_allowed and pnpcap != 24)
        if not n.get("wifi"):
            out.append(_item(G, f"nicpower-{n['guid']}", f"{n['name']}: power saving", "info" if needs else "ok",
                             (", ".join(p["name"] for p in active) + ("; Windows can turn it off" if off_allowed and pnpcap != 24 else "")) if needs else "off",
                             "Features such as Green Ethernet and Energy Efficient Ethernet lower the adapter's power use at idle, but they can cause micro-dropouts and variable latency. On a desktop the saving is a few tenths of a watt.",
                             [_act("nic.power", "Turn off the adapter's power saving", {"name": n["name"], "guid": n["guid"], "pnp": n["pnp"], "classKey": n.get("classKey"), "keywords": [p["kw"] for p in active]}, admin=True,
                                   confirm="The connection will drop for a few seconds while the adapter restarts.")] if needs else []))
        dns = n.get("dns") or []
        known = n.get("dohKnown") or []
        doh_on = [ip for ip, f in (n.get("doh") or {}).items() if f]
        if dns:
            if known and not doh_on:
                out.append(_item(G, f"doh-{n['guid']}", f"{n['name']}: DNS", "info", ", ".join(dns) + " · not encrypted",
                                 "These DNS servers support encryption (DNS over HTTPS): once it is on, your provider and anyone on the network can no longer see which sites you visit, at the cost of a few milliseconds the first time you open each site. The network test in the dashboard tells you which DNS is fastest for you.",
                                 [_act("dns.doh", "Encrypt DNS (DNS over HTTPS)", {"guid": n["guid"], "servers": known}, admin=True, recommended=False)]))
            else:
                out.append(_item(G, f"doh-{n['guid']}", f"{n['name']}: DNS", "ok" if doh_on else "info",
                                 ", ".join(dns) + (" · encrypted (DoH)" if doh_on else ""),
                                 "Encrypted: your provider cannot see the sites you look up." if doh_on else "DNS from the router or your provider, or servers that Windows cannot encrypt. The network test in the dashboard compares the fastest public DNS servers for you."))
    return out


def _privacy_items(R):
    out, G = [], "Privacy"
    p = R.get("privacy") or {}
    tel = p.get("telemetryPolicy") if p.get("telemetryPolicy") is not None else p.get("telemetry")
    out.append(_item(G, "telemetry", "Diagnostic data sent to Microsoft", "ok" if tel is not None and tel <= 1 else "info",
                     {0: "minimum (security)", 1: "required", 3: "optional"}.get(tel, "default setting (optional)"),
                     "The \"Required\" level sends only the data needed to keep Windows up to date and secure. The \"Optional\" level adds detailed usage data. On Windows Pro the lowest effective level is \"Required\".",
                     [] if tel is not None and tel <= 1 else [_act("reg.set", "Limit to required data", {"label": "telemetry", "items": [{"path": r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection", "name": "AllowTelemetry", "type": "DWord", "value": 1}]}, admin=True)]))
    user_items = []
    labels = []
    for key, path, name, val, lab in [
        ("adId", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 0, "advertising ID"),
        ("tailored", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Privacy", "TailoredExperiencesWithDiagnosticDataEnabled", 0, "tailored experiences"),
        ("silentApps", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SilentInstalledAppsEnabled", 0, "silent installation of promotional apps"),
        ("startSuggest", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338388Enabled", 0, "suggestions in the Start menu"),
        ("settingsSuggest", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338393Enabled", 0, "suggested content in Settings"),
        ("tipsSuggest", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338389Enabled", 0, "Windows tips and suggestions"),
        ("inking", r"HKCU:\SOFTWARE\Microsoft\Input\TIPC", "Enabled", 0, "sending of inking and typing data"),
        ("feedback", r"HKCU:\SOFTWARE\Microsoft\Siuf\Rules", "NumberOfSIUFInPeriod", 0, "feedback requests"),
    ]:
        if p.get(key) != val:
            user_items.append({"path": path, "name": name, "type": "DWord", "value": val})
            labels.append(lab)
    out.append(_item(G, "user", "Windows ads and suggestions", "ok" if not labels else "info",
                     "all turned off" if not labels else "on: " + ", ".join(labels),
                     "Advertising ID, apps that install themselves, suggestions in the Start menu and Settings, sending of what you type. Turning them off does not remove any Windows feature.",
                     [_act("reg.set", "Turn off ads and suggestions", {"label": "ads and suggestions", "items": user_items})] if user_items else []))
    if p.get("activityPolicy") != 0:
        out.append(_item(G, "activity", "Activity history", "info", "allowed",
                         "Windows records which apps and documents you open, for the timeline and to pick up your work on other devices.",
                         [_act("reg.set", "Turn off activity history", {"label": "activity history", "items": [{"path": r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\System", "name": "PublishUserActivities", "type": "DWord", "value": 0}]}, admin=True, recommended=False)]))
    return out


def _security_items(R):
    out, G = [], "Security"
    s = R.get("security") or {}
    d = s.get("defender")
    others = [a["name"] for a in s.get("av") or [] if "defender" not in (a.get("name") or "").lower()]
    if others:
        out.append(_item(G, "av", "Antivirus", "ok", ", ".join(others), "A third-party antivirus is registered in Windows Security: Defender steps aside automatically."))
    elif d:
        if d.get("rt"):
            out.append(_item(G, "av", "Microsoft Defender", "ok", f"on · definitions {d.get('sigAge', 0)} days old" + (" · tamper protection on" if d.get("tamper") else ""), "Real-time protection is on."))
        else:
            out.append(_item(G, "av", "Microsoft Defender", "bad", "real-time protection is OFF" + (" (with tamper protection on, Windows turns it back on by itself)" if d.get("tamper") else ""),
                             "Without real-time protection nothing checks downloaded files, attachments or USB drives. If this was a deliberate choice, at least run manual scans regularly.",
                             [_act("defender.rt", "Turn real-time protection back on", admin=True, recommended=False)],
                             links=[{"label": "Open Windows Security", "uri": "windowsdefender:"}]))
        if d.get("sigAge") and d["sigAge"] > 7:
            out.append(_item(G, "sig", "Antivirus definitions", "warn", f"{d['sigAge']} days old", "The definitions have not been updated for more than a week.",
                             links=[{"label": "Open Windows Update", "uri": "ms-settings:windowsupdate"}]))
    fw = s.get("firewall") or []
    offp = [f["name"] for f in fw if not f.get("on")]
    if fw:
        out.append(_item(G, "fw", "Windows Firewall", "bad" if offp else "ok", ("off for: " + ", ".join(offp)) if offp else "on for all profiles",
                         "The firewall blocks unsolicited incoming connections. It should stay on, especially on public networks.",
                         [_act("fw.on", "Turn the firewall back on", {"profiles": offp}, admin=True)] if offp else []))
    sb = s.get("secureBoot")
    out.append(_item(G, "sb", "Secure Boot", "ok" if sb == 1 else "warn" if sb == 0 else "info", {1: "on", 0: "off"}.get(sb, "cannot be detected (legacy BIOS?)"),
                     "Prevents unsigned bootloaders and drivers (rootkits) from starting. Some anti-cheat systems (for example Vanguard, FACEIT) require it. You turn it on in the BIOS."))
    tpm = s.get("tpm")
    out.append(_item(G, "tpm", "TPM", "ok" if tpm and tpm.get("ok") else "warn", tpm["name"] if tpm else "not found",
                     "The security chip used by BitLocker, Windows Hello and some anti-cheat systems. Windows 11 requires it."))
    vbs = s.get("vbs")
    out.append(_item(G, "vbs", "Core isolation (VBS / Memory integrity)", "ok" if s.get("hvci") else "info",
                     ("VBS running" if vbs == 2 else "VBS not running") + (" · Memory integrity on" if s.get("hvci") else " · Memory integrity off"),
                     "Memory integrity stops malicious drivers from modifying the kernel. It costs a few percentage points of FPS in CPU-bound games: it is a trade-off between security and performance.",
                     links=[{"label": "Open Core isolation", "uri": "windowsdefender://coreisolation"}]))
    if s.get("uac") == 0:
        out.append(_item(G, "uac", "User Account Control (UAC)", "bad", "off",
                         "Without UAC every program runs with full permissions: any malware can change the system without asking.",
                         [_act("reg.set", "Turn UAC back on (restart required)", {"label": "UAC", "items": [{"path": r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "name": "EnableLUA", "type": "DWord", "value": 1}]}, admin=True)]))
    if s.get("rdpDeny") == 0:
        out.append(_item(G, "rdp", "Remote Desktop", "warn", "on",
                         "The PC accepts Remote Desktop connections. If you do not use it, turn it off: it is one of the most attacked targets.",
                         [_act("reg.set", "Turn off Remote Desktop", {"label": "Remote Desktop", "items": [{"path": r"HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server", "name": "fDenyTSConnections", "type": "DWord", "value": 1}]}, admin=True, recommended=False)]))
    if s.get("smb1Server") == 1 or (s.get("smb1Client") is not None and s.get("smb1Client") != 4):
        out.append(_item(G, "smb1", "SMB1 protocol", "warn", "on",
                         "An obsolete file-sharing protocol, exploited by WannaCry. It is only needed for old NAS devices or network printers.",
                         [_act("smb1.off", "Turn off SMB1", admin=True, recommended=False)]))
    ra = s.get("remoteApps") or []
    rs = [x for x in s.get("remoteServices") or [] if x.get("start") == "Auto"]
    if ra or rs:
        out.append(_item(G, "remote", "Remote access programs", "warn" if rs else "info",
                         ", ".join(ra) + (f" · service always running: {', '.join(x['name'] for x in rs)}" if rs else ""),
                         "They let someone control the PC from a distance. They are the favorite channel of fake tech support scams. If you do not use them, uninstall them; if you do, turn off unattended access.",
                         links=[{"label": "Open Installed apps", "uri": "ms-settings:appsfeatures"}]))
    return out


def _driver_items(R):
    out, G = [], "Drivers and BIOS"
    b = R.get("bios") or {}
    bdate = b.get("date") or ""
    old = bdate and bdate < time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 365 * 86400))
    out.append(_item(G, "bios", "BIOS", "info" if old else "ok", f"{b.get('vendor', '')} {b.get('version', '')} dated {bdate} · {b.get('board') or b.get('model')}",
                     "BIOS updates fix CPU and RAM stability, compatibility and security issues. Check the manufacturer's website for a newer version (read the notes before updating)." + (" This BIOS is more than two years old." if old else ""),
                     links=[{"label": "Search for the latest BIOS", "uri": "https://www.google.com/search?q=" + (b.get("board") or b.get("model") or "").replace(" ", "+") + "+BIOS+download"}]))
    c = R.get("cpu") or {}
    mc = c.get("microcode")
    import re
    vmin = bool(re.search(r"i[579]-1[34][4-9]\d{2}(K|KF|KS|F|T)?\b", c.get("name") or "")) and not re.search(r"i[3579]-1[34]\d{3}(H|HX|U|P)\b", c.get("name") or "")
    if vmin:
        st = "bad" if mc and mc < 0x12B else "info" if mc and mc < 0x12F else "ok"
        out.append(_item(G, "microcode", "CPU microcode (Intel 13th/14th gen)", st, f"{c.get('name')} · 0x{mc:X}" if mc else c.get("name"),
                         "These CPUs can degrade over time (the Vmin Shift problem). The fix is in microcode 0x12B and later, which comes with the BIOS update; in the BIOS, use the \"Intel Default Settings\" profile."))
    for g in R.get("gpus") or []:
        pnp = (g.get("pnp") or "").upper()
        vendor = "NVIDIA" if "VEN_10DE" in pnp else "AMD" if "VEN_1002" in pnp else "Intel" if "VEN_8086" in pnp else ""
        if not vendor:
            continue
        url = {"NVIDIA": "https://www.nvidia.com/en-us/drivers/", "AMD": "https://www.amd.com/en/support/download/drivers.html", "Intel": "https://www.intel.com/content/www/us/en/support/detect.html"}[vendor]
        gd = g.get("date") or ""
        old = gd and gd < time.strftime("%Y-%m-%d", time.localtime(time.time() - 365 * 86400))
        out.append(_item(G, f"gpu-{g['name']}", f"Graphics driver: {g['name']}", "info" if old else "ok", f"{g.get('version')} dated {gd}",
                         ("Driver more than a year old: recent games and stability fixes need up-to-date drivers. " if old else "")
                         + "Always download from the official website; if you have problems, do a clean reinstall with DDU.",
                         links=[{"label": f"Official {vendor} drivers", "uri": url}]))
    vendors = {(d.get("provider") or "") for d in R.get("drivers") or []}
    chipset = "Intel" if any("intel" in v.lower() for v in vendors) else "AMD" if any("amd" in v.lower() or "advanced micro" in v.lower() for v in vendors) else ""
    if chipset:
        out.append(_item(G, "chipset", f"Chipset driver ({chipset})", "info", "check on the manufacturer's website", "The chipset driver handles power saving, USB and PCIe. Update it from the motherboard or CPU manufacturer's website.",
                         links=[{"label": f"{chipset} chipset drivers", "uri": "https://www.amd.com/en/support/download/drivers.html" if chipset == "AMD" else "https://www.intel.com/content/www/us/en/support/detect.html"}]))
    old2 = [d for d in R.get("drivers") or [] if d.get("date") and "2000" < d["date"] < time.strftime("%Y-%m-%d", time.localtime(time.time() - 3 * 365 * 86400))]
    if old2:
        out.append(_item(G, "olddrivers", "Very old drivers (more than 3 years)", "info", ", ".join(f"{d['name']} ({d['date']})" for d in old2[:5]) + (f" and {len(old2) - 5} more" if len(old2) > 5 else ""),
                         "They are not necessarily a problem, but if that device gives errors it is worth looking for a newer driver from the manufacturer."))
    pd = R.get("problemDevices") or []
    if pd:
        out.append(_item(G, "problems", "Devices with problems", "warn", ", ".join(f"{d['name']} (code {d['code']})" for d in pd[:5]),
                         "Device Manager reports an error for these devices: usually the right driver is missing.",
                         links=[{"label": "Open Device Manager", "uri": "devmgmt.msc"}]))
    return out


def evaluate(R):
    items = []
    for fn in (_power_items, _startup_items, _system_items, _network_items, _privacy_items, _security_items, _driver_items):
        try:
            items += fn(R)
        except Exception as e:  # a check that fails must not block the others
            items.append(_item("System", f"err-{fn.__name__}", "Check failed", "info", fn.__name__, str(e)))
    for it in items:
        it["id"] = f"{it['group']}:{it['key']}"
    return items


def _toggle_params(s):
    return {"scope": s["scope"], "name": s["name"], "folder": bool(s.get("folder")), "enable": not s.get("enabled")}


def startup_list(R):
    out = []
    for s in R.get("startup") or []:
        if not s.get("command") and not s.get("folder"):
            continue
        out.append({"uid": _uid("startup.toggle", _toggle_params(s)), "scope": s["scope"], "name": s["name"], "command": s.get("command") or "", "enabled": s.get("enabled"),
                    "folder": s.get("folder"), "exists": s.get("exeExists"), "signature": s.get("signature"), "admin": s["scope"] != "HKCU"})
    return sorted(out, key=lambda s: s["name"].lower())


class Auditor:
    def __init__(self):
        self.lock = threading.Lock()
        self.raw = None
        self.items = []
        self.updated = 0
        self.running = False
        self.error = ""

    def refresh(self):
        with self.lock:
            if self.running:
                return
            self.running = True
        try:
            raw = runner.run(_PS_GATHER, timeout=180).get("data") or {}
            items = evaluate(raw)
            with self.lock:
                self.raw, self.items, self.updated, self.error = raw, items, time.time(), ""
        except Exception as e:
            with self.lock:
                self.error = str(e)
        finally:
            with self.lock:
                self.running = False

    def resolve(self, uids):
        """Codes sent by the page -> actions. Only what the last check-up proposed exists here; the rest becomes an unknown action."""
        with self.lock:
            proposed = {a["uid"]: {"id": a["id"], "params": a["params"]} for i in self.items for a in i["actions"]}
            for s in (self.raw or {}).get("startup") or []:
                params = _toggle_params(s)
                proposed[_uid("startup.toggle", params)] = {"id": "startup.toggle", "params": params}
        return [proposed.get(u) for u in uids]

    def refresh_async(self):
        threading.Thread(target=self.refresh, daemon=True).start()

    def state(self):
        with self.lock:
            counts = {s: sum(1 for i in self.items if i["status"] == s) for s in ("ok", "info", "warn", "bad")}
            return {"items": self.items, "groups": GROUPS, "updated": self.updated, "running": self.running, "error": self.error,
                    "counts": counts, "startup": startup_list(self.raw or {})}


auditor = Auditor()

if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    t = time.time()
    auditor.refresh()
    st = auditor.state()
    print(f"{time.time() - t:.1f} s, error: {st['error'] or '-'}, counts {st['counts']}")
    for it in st["items"]:
        print(f"[{it['status']:4}] {it['group']:17} {it['title']}: {it['value']}" + (f"  -> {', '.join(a['label'] for a in it['actions'])}" if it["actions"] else ""))
    print(f"startup: {len(st['startup'])} entries")
