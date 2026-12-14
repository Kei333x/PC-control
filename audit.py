"""Controllo del PC (scheda "Ottimizzazione"): legge la configurazione senza modificarla e produce un elenco di
voci con stato (ok / info / warn / bad), spiegazione e, dove ha senso, le azioni per sistemarle (vedi actions.py).

Funziona senza permessi di amministratore: le poche informazioni non leggibili vengono segnalate come tali.
Gruppi: Alimentazione, Avvio automatico, Sistema, Rete, Privacy, Sicurezza, Driver e BIOS.
"""
import json
import os
import threading
import time

import runner

GUID_BALANCED = "381b4222-f694-41f0-9685-ff5bb260df2e"
GUID_HIGH = "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c"
GUID_ULTIMATE_PREFIX = "e9a42b02"  # il piano "Prestazioni eccellenti" originale; le copie hanno GUID casuali
USB_SUB, USB_SET = "2a737441-1930-4402-8d77-b2bebba308a3", "48e6b7a6-50f5-4782-a5d4-53bb8f07e226"
WIFI_SUB, WIFI_SET = "19cbb8fa-5279-450e-9fac-8a3d5fedd0c1", "12bbebe6-58d6-4636-95bb-3217ef867c1a"

GROUPS = ["Alimentazione", "Avvio automatico", "Sistema", "Rete", "Privacy", "Sicurezza", "Driver e BIOS"]

# ---------------------------------------------------------------- raccolta dati (PowerShell, sola lettura)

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

# --- alimentazione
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

# --- avvio automatico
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

# --- sistema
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

# --- rete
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

# --- sicurezza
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

# --- driver e BIOS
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


# ---------------------------------------------------------------- valutazione

def _act(aid, label, params=None, admin=False, confirm="", recommended=True):
    return {"id": aid, "label": label, "params": params or {}, "admin": admin, "confirm": confirm, "recommended": recommended}


def _open(label, uri):
    return {"id": "open", "label": label, "params": {"uri": uri}, "admin": False, "confirm": "", "recommended": False}


def _item(group, key, title, status, value, why, actions=None, links=None):
    return {"group": group, "key": key, "title": title, "status": status, "value": value, "why": why,
            "actions": actions or [], "links": links or []}


def _secs(v):
    if v is None:
        return "?"
    if v == 0:
        return "mai"
    return f"{v // 60} min" if v >= 60 else f"{v} s"


def _power_items(R):
    out, G = [], "Alimentazione"
    laptop = R.get("battery")
    sch = R.get("scheme") or {}
    guid = (sch.get("guid") or "").lower()
    name = sch.get("name") or guid
    if guid == GUID_BALANCED:
        out.append(_item(G, "plan", "Piano energetico", "ok", name,
                         "Bilanciato è il piano consigliato da Microsoft e da Intel/AMD per le CPU moderne: la CPU sale al massimo in pochi millisecondi quando serve e a riposo consuma e scalda meno."))
    else:
        perf = guid == GUID_HIGH or guid.startswith(GUID_ULTIMATE_PREFIX) or "eccellent" in name.lower() or "ultimate" in name.lower() or "elevat" in name.lower() or "high" in name.lower()
        out.append(_item(G, "plan", "Piano energetico", "warn" if perf else "info", name,
                         "Sulle CPU moderne (soprattutto Intel ibride con P-core ed E-core) i piani \"prestazioni elevate/eccellenti\" non danno più FPS misurabili ma tengono la CPU sempre al massimo: più consumo e calore. Con Bilanciato + modalità \"Prestazioni ottimali\" Windows assegna meglio i core.",
                         [_act("power.plan", "Passa a Bilanciato + Prestazioni ottimali")]))
    pw = R.get("power") or {}

    def pv(k, side="ac"):
        v = pw.get(k)
        return v.get(side) if v else None

    # Sospensione: su un fisso è una scelta personale; su un portatile si tocca solo con l'alimentatore collegato
    s_ac, s_dc = pv("sleep"), pv("sleep", "dc")
    items = [{"sub": "SUB_SLEEP", "set": "STANDBYIDLE", "ac": 0, "dc": None if laptop else 0},
             {"sub": "SUB_SLEEP", "set": "HIBERNATEIDLE", "ac": 0, "dc": None if laptop else 0},
             {"sub": "SUB_SLEEP", "set": "HYBRIDSLEEP", "ac": 0, "dc": None if laptop else 0}]
    out.append(_item(G, "sleep", "Sospensione automatica", "ok" if s_ac == 0 else "info",
                     ("mai" if s_ac == 0 else f"dopo {_secs(s_ac)}") + " (alimentazione da rete)" + ("" if not laptop else f", {_secs(s_dc)} a batteria"),
                     "Scelta personale. Se il PC deve restare sempre acceso (download, server, accesso remoto) la sospensione va disattivata; altrimenti risparmia energia." + (" Sul portatile si cambia solo con l'alimentatore collegato." if laptop else ""),
                     [] if s_ac == 0 else [_act("power.settings", "Non andare mai in sospensione", {"items": items, "label": "sospensione"}, recommended=False)]))
    d = pv("disk")
    out.append(_item(G, "disk", "Spegnimento dei dischi", "ok" if d == 0 else "info", "mai" if d == 0 else f"dopo {_secs(d)}",
                     "Spegnere i dischi meccanici a riposo fa risparmiare pochi watt ma causa attese di qualche secondo al risveglio e, su HDD usati come archivio, cicli di avvio frequenti. Sugli SSD non ha effetto.",
                     [] if d == 0 else [_act("power.settings", "Non spegnere mai i dischi", {"items": [{"sub": "SUB_DISK", "set": "DISKIDLE", "ac": 0, "dc": None if laptop else 0}], "label": "dischi"}, recommended=not laptop)]))
    u = pv("usb")
    if u is not None:
        out.append(_item(G, "usb", "Sospensione selettiva USB", "ok" if u == 0 else ("info" if laptop else "warn"), "disattivata" if u == 0 else "attiva",
                         "Mette in pausa le porte USB inattive. Su un fisso il risparmio è trascurabile e può causare disconnessioni di periferiche (schede audio, controller, dongle, dissipatori con display).",
                         [] if u == 0 else [_act("power.settings", "Disattiva la sospensione selettiva USB", {"items": [{"sub": USB_SUB, "set": USB_SET, "ac": 0, "dc": None if laptop else 0}], "label": "USB"}, recommended=not laptop)]))
    a = pv("aspm")
    if a is not None:
        out.append(_item(G, "aspm", "Risparmio energia del collegamento PCIe (ASPM)", "ok" if a == 0 else "info", ["disattivato", "moderato", "massimo"][a] if a in (0, 1, 2) else a,
                         "Abbassa il consumo dei collegamenti PCIe (scheda video, SSD NVMe) a riposo. Su un fisso guadagna pochi watt e può aggiungere latenza o, raramente, instabilità della scheda video.",
                         [] if a == 0 else [_act("power.settings", "Disattiva il risparmio PCIe", {"items": [{"sub": "SUB_PCIEXPRESS", "set": "ASPM", "ac": 0, "dc": None if laptop else 0}], "label": "PCIe"}, recommended=not laptop)]))
    w = pv("wifi")
    if w is not None and any(n.get("wifi") for n in R.get("nics") or []) or (w is not None and laptop):
        out.append(_item(G, "wifi", "Risparmio energetico del Wi-Fi", "ok" if w == 0 else "info", "prestazioni massime" if w == 0 else f"livello {w}",
                         "Con il risparmio attivo la scheda Wi-Fi può aumentare la latenza e perdere pacchetti nei giochi e nelle chiamate.",
                         [] if w == 0 else [_act("power.settings", "Wi-Fi a prestazioni massime", {"items": [{"sub": WIFI_SUB, "set": WIFI_SET, "ac": 0, "dc": None if laptop else 0}], "label": "Wi-Fi"}, recommended=not laptop)]))
    hb = R.get("hiberboot")
    if hb == 1:
        out.append(_item(G, "fastboot", "Avvio rapido", "info", "attivo",
                     "L'avvio rapido non spegne davvero il kernel: driver e aggiornamenti possono restare in uno stato \"sporco\" fino al prossimo riavvio, e crea problemi con il dual boot. Con un SSD il vantaggio è di pochi secondi.",
                     [_act("reg.set", "Disattiva l'avvio rapido", {"label": "avvio rapido", "items": [{"path": r"HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power", "name": "HiberbootEnabled", "type": "DWord", "value": 0}]}, admin=True, recommended=False)]))
    return out


def _startup_items(R):
    out, G = [], "Avvio automatico"
    st = R.get("startup") or []
    enabled = [s for s in st if s.get("enabled") and (s.get("command") or s.get("folder"))]
    orphans = [s for s in st if not s.get("command") and not s.get("folder")]
    broken = [s for s in st if s.get("command") and not s.get("exeExists") and s.get("enabled")]
    unsigned = [s for s in st if s.get("enabled") and s.get("signature") in ("NotSigned", "HashMismatch", "NotTrusted")]
    out.append(_item(G, "count", "Programmi all'avvio", "ok" if len(enabled) <= 8 else "info", f"{len(enabled)} attivi su {len(st) - len(orphans)}",
                     "Ogni programma all'avvio allunga l'accensione e resta in memoria. Disattiva quelli che non ti servono subito (si possono sempre aprire a mano): l'elenco completo, con interruttore, è qui sotto.",
                     links=[{"label": "Apri le impostazioni di avvio di Windows", "uri": "ms-settings:startupapps"}]))
    if orphans:
        out.append(_item(G, "orphans", "Voci orfane", "info", f"{len(orphans)}: " + ", ".join(o["name"] for o in orphans[:6]),
                         "Programmi disinstallati che hanno lasciato la loro voce nell'elenco di avvio di Gestione attività. Non fanno niente ma confondono.",
                         [_act("startup.orphans", "Rimuovi le voci orfane", {"items": [{"scope": o["scope"], "name": o["name"], "folder": False} for o in orphans]},
                               admin=any(o["scope"] != "HKCU" for o in orphans))]))
    if broken:
        out.append(_item(G, "broken", "Avvio di programmi inesistenti", "warn", ", ".join(b["name"] for b in broken[:6]),
                         "Queste voci avviano un file che non esiste più: Windows prova a eseguirle a ogni accesso, inutilmente.",
                         [_act("startup.toggle", f"Disattiva «{b['name']}»", {"scope": b["scope"], "name": b["name"], "folder": b.get("folder", False), "enable": False},
                               admin=b["scope"] != "HKCU") for b in broken[:6]]))
    if unsigned:
        out.append(_item(G, "unsigned", "Programmi all'avvio senza firma digitale", "warn", ", ".join(u["name"] for u in unsigned[:6]),
                         "Non si può verificare chi li ha prodotti. Se non li riconosci, cerca il nome online e valuta di disattivarli: molti malware si installano proprio qui. Se sono programmi tuoi o noti, ignora l'avviso."))
    if R.get("pendingReboot"):
        out.append(_item(G, "reboot", "Riavvio in sospeso", "warn", "sì",
                         "Windows Update o un'installazione aspetta un riavvio: finché non riavvii, aggiornamenti e driver restano a metà.",
                         links=[{"label": "Apri Windows Update", "uri": "ms-settings:windowsupdate"}]))
    up = R.get("uptimeDays") or 0
    if up >= 7:
        out.append(_item(G, "uptime", "PC acceso da molto", "info", f"{up:.0f} giorni",
                         "Un riavvio ogni tanto libera memoria persa dai driver, applica gli aggiornamenti e chiude processi bloccati."))
    return out


def _system_items(R):
    out, G = [], "Sistema"
    sv = R.get("services") or {}
    sm = sv.get("SysMain")
    if sm:
        off = sm["start"] == "Disabled"
        out.append(_item(G, "sysmain", "SysMain (precaricamento delle app)", "warn" if off else "ok", "disabilitato" if off else sm["start"],
                         "Carica in anticipo in memoria i programmi che usi spesso, che così si aprono prima. Disattivarlo era un consiglio dei tempi dei dischi meccanici: con SSD e RAM abbondante conviene tenerlo.",
                         [_act("svc.start", "Riattiva SysMain", {"name": "SysMain", "start": "auto"}, admin=True)] if off else []))
    ws = sv.get("WSearch")
    if ws:
        off = ws["start"] == "Disabled"
        out.append(_item(G, "wsearch", "Windows Search (indicizzazione)", "info" if off else "ok", "disabilitato" if off else ("automatico ritardato" if ws.get("delayed") else ws["start"]),
                         "Rende istantanee le ricerche nel menu Start, in Esplora file e in Outlook. Con avvio ritardato non pesa sull'accensione. Si può limitare alle cartelle utente da Impostazioni > Privacy > Ricerca in Windows.",
                         [_act("svc.start", "Riattiva Windows Search (avvio ritardato)", {"name": "WSearch", "start": "delayed-auto"}, admin=True, recommended=False)] if off else []))
    if not R.get("pagefile"):
        out.append(_item(G, "pagefile", "File di paging", "bad", "nessuno",
                         "Senza file di paging alcuni programmi vanno in errore quando la memoria si riempie e Windows non può salvare i dump delle schermate blu. Non migliora le prestazioni nemmeno con molta RAM.",
                         links=[{"label": "Apri Impostazioni di sistema avanzate", "uri": "SystemPropertiesAdvanced.exe"}]))
    else:
        out.append(_item(G, "pagefile", "File di paging", "ok", ", ".join(R["pagefile"]) + (" (gestito dal sistema)" if R.get("autoPagefile") else ""), "Presente."))
    cd = R.get("crashDump")
    if cd == 0:
        out.append(_item(G, "dump", "Dump delle schermate blu", "warn", "disattivati",
                         "Windows non salva informazioni sulle schermate blu: Crash Analyzer non potrà dirti quale driver le causa.",
                         [_act("reg.set", "Attiva il dump automatico", {"label": "dump automatico", "items": [{"path": r"HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl", "name": "CrashDumpEnabled", "type": "DWord", "value": 7}]}, admin=True)]))
    sd = R.get("sysDisk") or {}
    if sd.get("size"):
        pct = 100 * (1 - sd["free"] / sd["size"])
        out.append(_item(G, "space", "Spazio sul disco di sistema", "bad" if pct >= 95 else "warn" if pct >= 85 else "ok",
                         f"{sd['free'] / 2**30:.0f} GB liberi ({pct:.0f}% occupato)",
                         "Sopra l'85-90% di occupazione Windows fatica ad aggiornarsi e gli SSD rallentano. La scheda Pulizia mostra cosa si può liberare in sicurezza."))
    if R.get("insider"):
        out.append(_item(G, "insider", "Build di anteprima (Windows Insider)", "info", f"{R['insider']} · build {R.get('build')}",
                         "Le build Insider possono contenere bug e codice di debug. Per un PC di uso quotidiano una versione stabile è più prevedibile; uscirne in genere richiede una reinstallazione.",
                         links=[{"label": "Apri Programma Windows Insider", "uri": "ms-settings:windowsinsider"}]))
    wsl = R.get("wsl") or {}
    if wsl.get("installed") and not wsl.get("config") and (R.get("ramGB") or 0) >= 12:
        mem = max(4, round((R.get("ramGB") or 16) / 4))
        out.append(_item(G, "wslconfig", "Limiti di WSL / Docker", "info", "nessun .wslconfig",
                         f"Senza configurazione WSL e Docker possono prendersi fino a metà della RAM ({(R.get('ramGB') or 0) // 2} GB) e tutti i core. Un limite di {mem} GB con restituzione graduale della memoria evita rallentamenti mentre giochi o lavori.",
                         [_act("wsl.config", f"Crea .wslconfig ({mem} GB, restituzione della memoria)", {"memory": mem})]))
    gm = R.get("gameMode")
    if gm == 0:
        out.append(_item(G, "gamemode", "Modalità gioco di Windows", "info", "disattivata",
                         "Dà priorità al gioco in primo piano e sospende installazioni di aggiornamenti e notifiche mentre giochi.",
                         [_act("reg.set", "Attiva la Modalità gioco", {"label": "Modalità gioco", "items": [{"path": r"HKCU:\Software\Microsoft\GameBar", "name": "AutoGameModeEnabled", "type": "DWord", "value": 1}]})]))
    hags = R.get("hags")
    if hags is not None:
        out.append(_item(G, "hags", "Pianificazione GPU con accelerazione hardware", "ok" if hags == 2 else "info", "attiva" if hags == 2 else "disattivata",
                         "Riduce la latenza e serve alla generazione di frame (DLSS 3/4, FSR 3) sulle schede recenti. Si cambia da Impostazioni > Schermo > Grafica e richiede un riavvio.",
                         links=[{"label": "Apri le impostazioni della grafica", "uri": "ms-settings:display-advancedgraphics"}]))
    return out


def _network_items(R):
    out, G = [], "Rete"
    for n in R.get("nics") or []:
        title = f"{n['name']} · {n['desc']}"
        if "2.5G" in n["desc"].upper().replace(" ", "") or "2,5G" in n["desc"]:
            if n.get("bps") and n["bps"] < 2_000_000_000:
                out.append(_item(G, f"speed-{n['guid']}", f"{n['name']}: collegamento sotto la velocità della scheda", "info", f"{n['speed']} su una scheda 2,5 Gbit/s",
                                 "Conta solo se la tua connessione o la rete di casa superano 1 Gbit/s. Cause: porta del router o dello switch a 1 Gbit/s, cavo vecchio (serve almeno Cat5e, meglio Cat6)."))
        active = [p for p in n.get("props") or [] if p["value"] not in ("0", "")]
        off_allowed = n.get("allowOff")
        pnpcap = n.get("pnpCap")
        needs = bool(active) or (off_allowed and pnpcap != 24)
        if not n.get("wifi"):
            out.append(_item(G, f"nicpower-{n['guid']}", f"Risparmio energetico di {n['name']}", "info" if needs else "ok",
                             (", ".join(p["name"] for p in active) + ("; Windows può spegnerla" if off_allowed and pnpcap != 24 else "")) if needs else "disattivato",
                             "Funzioni come Green Ethernet ed Energy Efficient Ethernet abbassano i consumi della scheda a riposo, ma possono causare micro-interruzioni e latenza variabile. Su un fisso il risparmio è di pochi decimi di watt.",
                             [_act("nic.power", "Disattiva il risparmio energetico della scheda", {"name": n["name"], "guid": n["guid"], "pnp": n["pnp"], "classKey": n.get("classKey"), "keywords": [p["kw"] for p in active]}, admin=True,
                                   confirm="La connessione si interromperà per qualche secondo mentre la scheda si riavvia.")] if needs else []))
        dns = n.get("dns") or []
        known = n.get("dohKnown") or []
        doh_on = [ip for ip, f in (n.get("doh") or {}).items() if f]
        if dns:
            if known and not doh_on:
                out.append(_item(G, f"doh-{n['guid']}", f"DNS di {n['name']}", "info", ", ".join(dns) + " · non cifrato",
                                 "Questi server DNS supportano la cifratura (DNS over HTTPS): attivandola, l'operatore e chi è sulla rete non vedono più quali siti visiti, al costo di pochi millisecondi alla prima apertura di ogni sito. Il test di rete nella dashboard dice quale DNS è più veloce da te.",
                                 [_act("dns.doh", "Cifra il DNS (DNS over HTTPS)", {"guid": n["guid"], "servers": known}, admin=True, recommended=False)]))
            else:
                out.append(_item(G, f"doh-{n['guid']}", f"DNS di {n['name']}", "ok" if doh_on else "info",
                                 ", ".join(dns) + (" · cifrato (DoH)" if doh_on else ""),
                                 "Cifrato: l'operatore non vede i siti che risolvi." if doh_on else "DNS del router o dell'operatore, oppure server che Windows non sa cifrare. Il test di rete nella dashboard confronta i DNS pubblici più veloci da te."))
    return out


def _privacy_items(R):
    out, G = [], "Privacy"
    p = R.get("privacy") or {}
    tel = p.get("telemetryPolicy") if p.get("telemetryPolicy") is not None else p.get("telemetry")
    out.append(_item(G, "telemetry", "Dati diagnostici inviati a Microsoft", "ok" if tel is not None and tel <= 1 else "info",
                     {0: "minimi (sicurezza)", 1: "obbligatori", 3: "facoltativi"}.get(tel, "impostazione predefinita (facoltativi)"),
                     "Il livello \"obbligatori\" invia solo i dati necessari a tenere Windows aggiornato e sicuro. Quello \"facoltativo\" aggiunge dati d'uso dettagliati. Su Windows Pro il livello minimo effettivo è \"obbligatori\".",
                     [] if tel is not None and tel <= 1 else [_act("reg.set", "Limita ai dati obbligatori", {"label": "telemetria", "items": [{"path": r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\DataCollection", "name": "AllowTelemetry", "type": "DWord", "value": 1}]}, admin=True)]))
    user_items = []
    labels = []
    for key, path, name, val, lab in [
        ("adId", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\AdvertisingInfo", "Enabled", 0, "ID pubblicitario"),
        ("tailored", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Privacy", "TailoredExperiencesWithDiagnosticDataEnabled", 0, "esperienze personalizzate"),
        ("silentApps", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SilentInstalledAppsEnabled", 0, "installazione silenziosa di app promozionali"),
        ("startSuggest", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338388Enabled", 0, "suggerimenti nel menu Start"),
        ("settingsSuggest", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338393Enabled", 0, "contenuti suggeriti nelle Impostazioni"),
        ("tipsSuggest", r"HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\ContentDeliveryManager", "SubscribedContent-338389Enabled", 0, "suggerimenti e consigli di Windows"),
        ("inking", r"HKCU:\SOFTWARE\Microsoft\Input\TIPC", "Enabled", 0, "invio di input e scrittura"),
        ("feedback", r"HKCU:\SOFTWARE\Microsoft\Siuf\Rules", "NumberOfSIUFInPeriod", 0, "richieste di feedback"),
    ]:
        if p.get(key) != val:
            user_items.append({"path": path, "name": name, "type": "DWord", "value": val})
            labels.append(lab)
    out.append(_item(G, "user", "Pubblicità e suggerimenti di Windows", "ok" if not labels else "info",
                     "tutto disattivato" if not labels else "attivi: " + ", ".join(labels),
                     "ID pubblicitario, app installate da sole, suggerimenti nel menu Start e nelle Impostazioni, invio di quello che scrivi. Disattivarli non toglie nessuna funzione di Windows.",
                     [_act("reg.set", "Disattiva pubblicità e suggerimenti", {"label": "pubblicità e suggerimenti", "items": user_items})] if user_items else []))
    if p.get("activityPolicy") != 0:
        out.append(_item(G, "activity", "Cronologia attività", "info", "consentita",
                         "Windows registra quali app e documenti apri per la sequenza temporale e per riprendere il lavoro su altri dispositivi.",
                         [_act("reg.set", "Disattiva la cronologia attività", {"label": "cronologia attività", "items": [{"path": r"HKLM:\SOFTWARE\Policies\Microsoft\Windows\System", "name": "PublishUserActivities", "type": "DWord", "value": 0}]}, admin=True, recommended=False)]))
    return out


def _security_items(R):
    out, G = [], "Sicurezza"
    s = R.get("security") or {}
    d = s.get("defender")
    others = [a["name"] for a in s.get("av") or [] if "defender" not in (a.get("name") or "").lower()]
    if others:
        out.append(_item(G, "av", "Antivirus", "ok", ", ".join(others), "Un antivirus di terze parti è registrato in Sicurezza di Windows: Defender si fa da parte automaticamente."))
    elif d:
        if d.get("rt"):
            out.append(_item(G, "av", "Microsoft Defender", "ok", f"attivo · firme di {d.get('sigAge', 0)} giorni fa" + (" · protezione da manomissioni attiva" if d.get("tamper") else ""), "Protezione in tempo reale attiva."))
        else:
            out.append(_item(G, "av", "Microsoft Defender", "bad", "protezione in tempo reale DISATTIVATA" + (" (con la protezione da manomissioni attiva Windows la riaccende da solo)" if d.get("tamper") else ""),
                             "Senza protezione in tempo reale nessuno controlla i file scaricati, gli allegati e le chiavette. Se è stata una scelta, almeno esegui scansioni manuali periodiche.",
                             [_act("defender.rt", "Riattiva la protezione in tempo reale", admin=True, recommended=False)],
                             links=[{"label": "Apri Sicurezza di Windows", "uri": "windowsdefender:"}]))
        if d.get("sigAge") and d["sigAge"] > 7:
            out.append(_item(G, "sig", "Firme antivirus", "warn", f"vecchie di {d['sigAge']} giorni", "Le definizioni non si aggiornano da più di una settimana.",
                             links=[{"label": "Apri Windows Update", "uri": "ms-settings:windowsupdate"}]))
    fw = s.get("firewall") or []
    offp = [f["name"] for f in fw if not f.get("on")]
    if fw:
        out.append(_item(G, "fw", "Firewall di Windows", "bad" if offp else "ok", ("disattivato per: " + ", ".join(offp)) if offp else "attivo su tutti i profili",
                         "Il firewall blocca le connessioni in ingresso non richieste. Va tenuto attivo, soprattutto sulle reti pubbliche.",
                         [_act("fw.on", "Riattiva il firewall", {"profiles": offp}, admin=True)] if offp else []))
    sb = s.get("secureBoot")
    out.append(_item(G, "sb", "Avvio protetto (Secure Boot)", "ok" if sb == 1 else "warn" if sb == 0 else "info", {1: "attivo", 0: "disattivato"}.get(sb, "non rilevabile (BIOS legacy?)"),
                     "Impedisce l'avvio di bootloader e driver non firmati (rootkit). Alcuni anti-cheat (es. Vanguard, FACEIT) lo richiedono. Si attiva dal BIOS."))
    tpm = s.get("tpm")
    out.append(_item(G, "tpm", "TPM", "ok" if tpm and tpm.get("ok") else "warn", tpm["name"] if tpm else "non trovato",
                     "Il chip di sicurezza usato da BitLocker, Windows Hello e da alcuni anti-cheat. Windows 11 lo richiede."))
    vbs = s.get("vbs")
    out.append(_item(G, "vbs", "Isolamento core (VBS / Integrità della memoria)", "ok" if s.get("hvci") else "info",
                     ("VBS attivo" if vbs == 2 else "VBS non attivo") + (" · integrità della memoria attiva" if s.get("hvci") else " · integrità della memoria disattivata"),
                     "L'integrità della memoria impedisce ai driver malevoli di modificare il kernel. Costa pochi punti percentuali di FPS nei giochi limitati dalla CPU: è uno scambio tra sicurezza e prestazioni.",
                     links=[{"label": "Apri Isolamento core", "uri": "windowsdefender://coreisolation"}]))
    if s.get("uac") == 0:
        out.append(_item(G, "uac", "Controllo account utente (UAC)", "bad", "disattivato",
                         "Senza UAC ogni programma gira con tutti i permessi: qualsiasi malware può modificare il sistema senza chiedere.",
                         [_act("reg.set", "Riattiva UAC (serve un riavvio)", {"label": "UAC", "items": [{"path": r"HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System", "name": "EnableLUA", "type": "DWord", "value": 1}]}, admin=True)]))
    if s.get("rdpDeny") == 0:
        out.append(_item(G, "rdp", "Desktop remoto", "warn", "attivo",
                         "Il PC accetta connessioni Desktop remoto. Se non lo usi, disattivalo: è uno dei bersagli più attaccati.",
                         [_act("reg.set", "Disattiva Desktop remoto", {"label": "Desktop remoto", "items": [{"path": r"HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server", "name": "fDenyTSConnections", "type": "DWord", "value": 1}]}, admin=True, recommended=False)]))
    if s.get("smb1Server") == 1 or (s.get("smb1Client") is not None and s.get("smb1Client") != 4):
        out.append(_item(G, "smb1", "Protocollo SMB1", "warn", "attivo",
                         "Protocollo di condivisione file obsoleto, sfruttato da WannaCry. Serve solo per vecchi NAS o stampanti di rete.",
                         [_act("smb1.off", "Disattiva SMB1", admin=True, recommended=False)]))
    ra = s.get("remoteApps") or []
    rs = [x for x in s.get("remoteServices") or [] if x.get("start") == "Auto"]
    if ra or rs:
        out.append(_item(G, "remote", "Programmi di accesso remoto", "warn" if rs else "info",
                         ", ".join(ra) + (f" · servizio sempre attivo: {', '.join(x['name'] for x in rs)}" if rs else ""),
                         "Permettono a qualcuno di controllare il PC da lontano. Sono il canale preferito delle truffe del finto supporto tecnico. Se non li usi, disinstallali; se li usi, disattiva l'accesso non presidiato.",
                         links=[{"label": "Apri App installate", "uri": "ms-settings:appsfeatures"}]))
    return out


def _driver_items(R):
    out, G = [], "Driver e BIOS"
    b = R.get("bios") or {}
    bdate = b.get("date") or ""
    old = bdate and bdate < time.strftime("%Y-%m-%d", time.localtime(time.time() - 2 * 365 * 86400))
    out.append(_item(G, "bios", "BIOS", "info" if old else "ok", f"{b.get('vendor', '')} {b.get('version', '')} del {bdate} · {b.get('board') or b.get('model')}",
                     "Gli aggiornamenti del BIOS correggono stabilità di CPU e RAM, compatibilità e sicurezza. Controlla sul sito del produttore se esiste una versione più recente (leggi le note prima di aggiornare)." + (" Questo BIOS ha più di due anni." if old else ""),
                     links=[{"label": "Cerca il BIOS più recente", "uri": "https://www.google.com/search?q=" + (b.get("board") or b.get("model") or "").replace(" ", "+") + "+BIOS+download"}]))
    c = R.get("cpu") or {}
    mc = c.get("microcode")
    import re
    vmin = bool(re.search(r"i[579]-1[34][4-9]\d{2}(K|KF|KS|F|T)?\b", c.get("name") or "")) and not re.search(r"i[3579]-1[34]\d{3}(H|HX|U|P)\b", c.get("name") or "")
    if vmin:
        st = "bad" if mc and mc < 0x12B else "info" if mc and mc < 0x12F else "ok"
        out.append(_item(G, "microcode", "Microcode della CPU (Intel 13a/14a gen)", st, f"{c.get('name')} · 0x{mc:X}" if mc else c.get("name"),
                         "Queste CPU possono degradarsi nel tempo (problema Vmin Shift). La correzione è nel microcode 0x12B e successivi, che arriva con l'aggiornamento del BIOS; nel BIOS va usato il profilo \"Intel Default Settings\"."))
    for g in R.get("gpus") or []:
        pnp = (g.get("pnp") or "").upper()
        vendor = "NVIDIA" if "VEN_10DE" in pnp else "AMD" if "VEN_1002" in pnp else "Intel" if "VEN_8086" in pnp else ""
        if not vendor:
            continue
        url = {"NVIDIA": "https://www.nvidia.com/it-it/drivers/", "AMD": "https://www.amd.com/it/support/download/drivers.html", "Intel": "https://www.intel.it/content/www/it/it/support/detect.html"}[vendor]
        gd = g.get("date") or ""
        old = gd and gd < time.strftime("%Y-%m-%d", time.localtime(time.time() - 365 * 86400))
        out.append(_item(G, f"gpu-{g['name']}", f"Driver video: {g['name']}", "info" if old else "ok", f"{g.get('version')} del {gd}",
                         ("Driver di più di un anno fa: i giochi recenti e le correzioni di stabilità richiedono driver aggiornati. " if old else "")
                         + "Scarica sempre dal sito ufficiale; in caso di problemi, reinstallazione pulita con DDU.",
                         links=[{"label": f"Driver ufficiali {vendor}", "uri": url}]))
    vendors = {(d.get("provider") or "") for d in R.get("drivers") or []}
    chipset = "Intel" if any("intel" in v.lower() for v in vendors) else "AMD" if any("amd" in v.lower() or "advanced micro" in v.lower() for v in vendors) else ""
    if chipset:
        out.append(_item(G, "chipset", f"Driver del chipset ({chipset})", "info", "da controllare sul sito del produttore", "Il driver del chipset gestisce risparmio energetico, USB e PCIe. Aggiornalo dal sito del produttore della scheda madre o della CPU.",
                         links=[{"label": f"Driver chipset {chipset}", "uri": "https://www.amd.com/it/support/download/drivers.html" if chipset == "AMD" else "https://www.intel.it/content/www/it/it/support/detect.html"}]))
    old2 = [d for d in R.get("drivers") or [] if d.get("date") and "2000" < d["date"] < time.strftime("%Y-%m-%d", time.localtime(time.time() - 3 * 365 * 86400))]
    if old2:
        out.append(_item(G, "olddrivers", "Driver molto vecchi (più di 3 anni)", "info", ", ".join(f"{d['name']} ({d['date']})" for d in old2[:5]) + (f" e altri {len(old2) - 5}" if len(old2) > 5 else ""),
                         "Non sono per forza un problema, ma se quel dispositivo dà errori conviene cercare un driver più recente dal produttore."))
    pd = R.get("problemDevices") or []
    if pd:
        out.append(_item(G, "problems", "Dispositivi con problemi", "warn", ", ".join(f"{d['name']} (codice {d['code']})" for d in pd[:5]),
                         "Gestione dispositivi segnala un errore per questi dispositivi: di solito manca il driver giusto.",
                         links=[{"label": "Apri Gestione dispositivi", "uri": "devmgmt.msc"}]))
    return out


def evaluate(R):
    items = []
    for fn in (_power_items, _startup_items, _system_items, _network_items, _privacy_items, _security_items, _driver_items):
        try:
            items += fn(R)
        except Exception as e:  # un controllo che fallisce non deve bloccare gli altri
            items.append(_item("Sistema", f"err-{fn.__name__}", "Controllo non riuscito", "info", fn.__name__, str(e)))
    for it in items:
        it["id"] = f"{it['group']}:{it['key']}"
    return items


def startup_list(R):
    out = []
    for s in R.get("startup") or []:
        if not s.get("command") and not s.get("folder"):
            continue
        out.append({"scope": s["scope"], "name": s["name"], "command": s.get("command") or "", "enabled": s.get("enabled"),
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
    print(f"{time.time() - t:.1f} s, errore: {st['error'] or '-'}, conteggi {st['counts']}")
    for it in st["items"]:
        print(f"[{it['status']:4}] {it['group']:17} {it['title']}: {it['value']}" + (f"  -> {', '.join(a['label'] for a in it['actions'])}" if it["actions"] else ""))
    print(f"avvio: {len(st['startup'])} voci")
