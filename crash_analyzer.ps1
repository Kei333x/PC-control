# ============================================================================
#  Crash Analyzer - Windows crash / sudden shutdown analysis
#  (bilingual: report and menu in English or Italian, see -Lang)
#
#  Collects events, dumps, hardware details, disk SMART data, drivers and the
#  graphics card PCIe link; runs optional tests and writes an HTML + TXT +
#  JSON + ZIP report. Does not change the system (read-only chkdsk, sfc /verifyonly).
#  The only possible installation is WinDbg, and only when requested.
#
#  Usage:  powershell -ExecutionPolicy Bypass -File crash_analyzer.ps1
#            [-Mode quick|full] [-Days 90] [-Lang it|en] [-OutDir folder]
#            [-Json] [-StatusFile file] [-WorkDir folder] [-WinDbg ask|install|skip] [-NoOpen] [-NoZip]
#  Without -Mode it shows an interactive menu (including the language choice).
#  Requires administrator rights to read dumps and some logs.
#  Compatible with Windows PowerShell 5.1 and PowerShell 7.
# ============================================================================
param(
  [ValidateSet('', 'quick', 'full')][string]$Mode = '',
  [int]$Days = 0,
  [ValidateSet('', 'it', 'en')][string]$Lang = '',
  [string]$OutDir = '',
  [switch]$Json,
  [string]$StatusFile = '',
  [string]$WorkDir = '',  # used by the dashboard: working folder, which also contains status.json
  [ValidateSet('', 'ask', 'install', 'skip')][string]$WinDbg = '',
  [switch]$NoOpen,
  [switch]$NoZip
)

$ScriptVersion = '2.0.0'
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'

# Only folders that need administrator rights to be changed: by default PowerShell loads commands from the user's Documents
# folder first, and programs from the user's PATH. It also drops the PowerShell 7 modules, which break Windows PowerShell 5.1.
$SysDir = [Environment]::SystemDirectory
$WinRoot = [IO.Path]::GetDirectoryName($SysDir)
$ProgDir = [Environment]::GetFolderPath([Environment+SpecialFolder]::ProgramFiles)
$env:SystemRoot = $WinRoot; $env:windir = $WinRoot
$env:PSModulePath = "$PSHOME\Modules;$SysDir\WindowsPowerShell\v1.0\Modules"
$env:Path = "$SysDir;$WinRoot;$SysDir\Wbem;$SysDir\WindowsPowerShell\v1.0;$ProgDir\NVIDIA Corporation\NVSMI"
try { [Threading.Thread]::CurrentThread.CurrentCulture = 'en-US' } catch {}

# ---------------------------------------------------------------- parameters (also from environment variables)
if (-not $Mode -and $env:CRASH_MODE) { $Mode = @{ '1' = 'quick'; '2' = 'full'; 'quick' = 'quick'; 'full' = 'full' }["$env:CRASH_MODE".ToLower()] }
if (-not $Days) { $Days = if ($env:CRASH_DAYS) { [int]$env:CRASH_DAYS } else { 90 } }
if (-not $Lang -and $env:CRASH_LANG -in 'it', 'en') { $Lang = $env:CRASH_LANG }
if (-not $Lang) { $Lang = 'en' }
if (-not $WinDbg -and $env:CRASH_WINDBG) { $WinDbg = $env:CRASH_WINDBG }
if (-not $OutDir -and $env:CRASH_OUTDIR) { $OutDir = $env:CRASH_OUTDIR }
$Interactive = -not $Mode
if (-not $WinDbg) { $WinDbg = if ($Interactive) { 'ask' } else { 'skip' } }

function L([string]$en, [string]$it) { if ($script:Lang -eq 'it') { $it } else { $en } }

$script:StepN = 0
$script:StepTotal = 8
$T0 = Get-Date
function Set-Status($state, $text, $extra = @{}) {
  if (-not $StatusFile) { return }
  $o = [ordered]@{ state = $state; step = $script:StepN; total = $script:StepTotal; text = $text; mode = $Mode; lang = $Lang; started = $T0.ToString('s'); updated = (Get-Date).ToString('s'); pid = $PID }
  foreach ($k in $extra.Keys) { $o[$k] = $extra[$k] }
  try { [IO.File]::WriteAllText($StatusFile, ($o | ConvertTo-Json -Compress), (New-Object Text.UTF8Encoding $false)) } catch {}
}

# ---------------------------------------------------------------- interactive menu
if ($Interactive) {
  try { $Host.UI.RawUI.WindowTitle = 'Crash Analyzer' } catch {}
  while (-not $Mode) {
    Clear-Host
    Write-Host ''
    Write-Host '  =====================================================' -ForegroundColor Green
    Write-Host (L '   WINDOWS CRASH AND SUDDEN SHUTDOWN ANALYSIS' '   ANALISI DI CRASH E SPEGNIMENTI IMPROVVISI') -ForegroundColor Green
    Write-Host '  =====================================================' -ForegroundColor Green
    Write-Host ''
    Write-Host (L '  1) QUICK analysis (2-5 minutes)   - events, dumps, hardware, disks, drivers' '  1) Analisi RAPIDA (2-5 minuti)    - eventi, dump, hardware, dischi, driver')
    Write-Host (L '  2) FULL analysis  (15-40 minutes) - quick analysis + WinDbg on the dumps,' '  2) Analisi COMPLETA (15-40 minuti) - rapida + WinDbg sui dump, chkdsk, sfc,')
    Write-Host (L '                                      chkdsk, sfc, RAM test and disk test' '                                       test della RAM e test del disco')
    Write-Host ''
    Write-Host (L '  L) Lingua: italiano' '  L) Language: English')
    Write-Host ''
    $a = Read-Host (L '  Type 1, 2 or L and press Enter [1]' '  Scrivi 1, 2 oppure L e premi Invio [1]')
    switch -Regex ($a) {
      '^\s*$' { $Mode = 'quick' }
      '^\s*1\s*$' { $Mode = 'quick' }
      '^\s*2\s*$' { $Mode = 'full' }
      '^\s*[lL]\s*$' { $Lang = if ($Lang -eq 'it') { 'en' } else { 'it' } }
    }
  }
}
$Full = ($Mode -eq 'full')
if ($Full) { $script:StepTotal = 13 }
$Cul = [Globalization.CultureInfo]::GetCultureInfo($(if ($Lang -eq 'it') { 'it-IT' } else { 'en-US' }))

$since = (Get-Date).AddDays(-$Days)
$DF = 'yyyy-MM-dd HH:mm'
$stamp = Get-Date -Format 'yyyyMMdd-HHmm'
if (-not $OutDir) {
  $desk = [Environment]::GetFolderPath('Desktop')
  if (-not $desk -or -not (Test-Path $desk)) { $desk = $env:PUBLIC }
  $OutDir = Join-Path $desk "Crash-Report-$env:COMPUTERNAME-$stamp"
}

# With administrator rights the report is created in a folder that no other program can change, then copied to its
# destination with the rights of the user: a link placed in a user folder cannot redirect what this script writes.
$FinalDir = $OutDir
$WorkBase = Join-Path $ProgDir 'PC-control-work'
$AsAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($WorkDir) { $StatusFile = Join-Path $WorkDir 'status.json' }
elseif ($AsAdmin) { $WorkDir = Join-Path $WorkBase ([Guid]::NewGuid().ToString('N')) }
if ($WorkDir) {
  if ($AsAdmin) {
    if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($WorkDir)) -ne $WorkBase) { Write-Host "WorkDir: $WorkBase"; exit 2 }
    # leftovers of interrupted runs
    Get-ChildItem -LiteralPath $WorkBase -Directory -ErrorAction SilentlyContinue | Where-Object { $_.Name -ne 'symbols' -and $_.CreationTime -lt (Get-Date).AddDays(-1) } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    $acl = New-Object Security.AccessControl.DirectorySecurity
    $acl.SetSecurityDescriptorSddlForm('O:BAD:P(A;OICI;FA;;;BA)(A;OICI;FA;;;SY)')
    if ($PSVersionTable.PSVersion.Major -ge 6) { [void][IO.FileSystemAclExtensions]::CreateDirectory($acl, $WorkDir) } else { [void][IO.Directory]::CreateDirectory($WorkDir, $acl) }
  }
  $env:TEMP = Join-Path $WorkDir 'tmp'; $env:TMP = $env:TEMP; $env:LIB = $null
  New-Item -ItemType Directory -Force -Path $env:TEMP | Out-Null
  $OutDir = Join-Path $WorkDir (Split-Path $FinalDir -Leaf)
  Add-Type -TypeDefinition @'
using System;
using System.ComponentModel;
using System.IO;
using System.Runtime.InteropServices;
public static class DesktopUser {
  [DllImport("user32.dll")] static extern IntPtr GetShellWindow();
  [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr window, out uint pid);
  [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
  [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
  [DllImport("advapi32.dll", SetLastError = true)] static extern bool OpenProcessToken(IntPtr process, uint access, out IntPtr token);
  [DllImport("advapi32.dll", SetLastError = true)] static extern bool ImpersonateLoggedOnUser(IntPtr token);
  [DllImport("advapi32.dll", SetLastError = true)] static extern bool RevertToSelf();
  [DllImport("advapi32.dll", SetLastError = true)] static extern bool GetTokenInformation(IntPtr token, int cls, IntPtr buffer, int size, out int needed);
  [DllImport("advapi32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool ConvertSidToStringSidW(IntPtr sid, out string text);
  static IntPtr Token() { // File Explorer runs as the user of the desktop, without administrator rights
    uint pid; IntPtr token;
    GetWindowThreadProcessId(GetShellWindow(), out pid);
    IntPtr process = pid == 0 ? IntPtr.Zero : OpenProcess(0x1000, false, pid);
    if (process == IntPtr.Zero) throw new InvalidOperationException("File Explorer is not running");
    try { if (!OpenProcessToken(process, 0xA, out token)) throw new Win32Exception(); } finally { CloseHandle(process); }
    return token;
  }
  public static string Sid() {
    IntPtr token = Token(), buffer = Marshal.AllocHGlobal(256);
    try {
      int n; string sid;
      if (!GetTokenInformation(token, 1, buffer, 256, out n) || !ConvertSidToStringSidW(Marshal.ReadIntPtr(buffer), out sid)) throw new Win32Exception();
      return sid;
    } finally { Marshal.FreeHGlobal(buffer); CloseHandle(token); }
  }
  public static void Copy(string folder, string target, string zip, string targetZip, string last) {
    IntPtr token = Token();
    try {
      if (!ImpersonateLoggedOnUser(token)) throw new Win32Exception();
      try {
        Tree(folder, target, last);
        if (!string.IsNullOrEmpty(zip)) File.Copy(zip, targetZip, true);
        string end = Path.Combine(folder, last);
        if (File.Exists(end)) File.Copy(end, Path.Combine(target, last), true);
      } finally { if (!RevertToSelf()) Environment.FailFast("RevertToSelf"); }
    } finally { CloseHandle(token); }
  }
  static void Tree(string from, string to, string except) {
    Directory.CreateDirectory(to);
    foreach (string f in Directory.GetFiles(from)) if (except == null || Path.GetFileName(f) != except) File.Copy(f, Path.Combine(to, Path.GetFileName(f)), true);
    foreach (string d in Directory.GetDirectories(from)) Tree(d, Path.Combine(to, Path.GetFileName(d)), null);
  }
}
'@
  if ($AsAdmin) {
    try {
      $acl = Get-Acl -LiteralPath $WorkDir
      $acl.AddAccessRule((New-Object Security.AccessControl.FileSystemAccessRule (New-Object Security.Principal.SecurityIdentifier ([DesktopUser]::Sid())), 'ReadAndExecute', 'ContainerInherit, ObjectInherit', 'None', 'Allow'))
      Set-Acl -LiteralPath $WorkDir -AclObject $acl
    } catch { Write-Host "  $_" -ForegroundColor Yellow }
  }
}
$RawDir = Join-Path $OutDir 'data'
New-Item -ItemType Directory -Force -Path $RawDir | Out-Null

function Step($t) {
  $script:StepN++
  Write-Host ''; Write-Host ("[{0}/{1}] {2}" -f $script:StepN, $script:StepTotal, $t) -ForegroundColor Cyan
  Set-Status 'running' $t
}
function Info($t) { Write-Host "    $t" }
function Warn($t) { Write-Host "    ! $t" -ForegroundColor Yellow }
function Enc($s) { [Net.WebUtility]::HtmlEncode([string]$s) }
function GUrl($q) { 'https://www.google.com/search?q=' + [Uri]::EscapeDataString(([string]$q).Trim()) }
function Iso($d) { if ($d -is [datetime]) { $d.ToString('s') } else { $d } }

# Findings: Link = event category key (e.g. 'ntfs') or section id (e.g. 'sec-disks'); Query = Google search
$Findings = New-Object System.Collections.ArrayList
function Add-Finding($sev, $title, $detail, $action, $link = '', $query = '') {
  [void]$Findings.Add([pscustomobject]@{ Sev = $sev; Title = $title; Detail = $detail; Action = $action; Link = $link; Query = $query })
}
$SevLabel = @{ HIGH = (L 'HIGH' 'ALTA'); MEDIUM = (L 'MEDIUM' 'MEDIA'); INFO = 'INFO' }

Set-Status 'running' (L 'Starting' 'Avvio')
Write-Host ''
Write-Host ((L '  Mode: {0} - last {1} days - report folder: {2}' '  Modalità: {0} - ultimi {1} giorni - cartella del report: {2}') -f $(if ($Full) { L 'full' 'completa' } else { L 'quick' 'rapida' }), $Days, $FinalDir)

try {
# ---------------------------------------------------------------- helpers
$EventReadErrors = @{}  # log name -> error: an unreadable log must not look like a log without events
function Get-Events([hashtable]$f, [int]$max = 5000) {
  try { return @(Get-WinEvent -FilterHashtable $f -MaxEvents $max -ErrorAction Stop) } catch { $failure = $_ }
  if ($failure.FullyQualifiedErrorId -match '^(NoMatchingProvidersFound|LogsAndProvidersDontOverlap),') { return @() }
  if ($failure.FullyQualifiedErrorId -match '^NoMatchingEventsFound,') {
    # Without read permission a filtered query also answers "no events": a plain read tells the two cases apart
    try { $null = Get-WinEvent -LogName $f.LogName -MaxEvents 1 -ErrorAction Stop; return @() } catch { $failure = $_ }
    if ($failure.FullyQualifiedErrorId -match '^NoMatchingEventsFound,') { return @() }
  }
  $EventReadErrors[$f.LogName] = "$failure"
  @()
}
function EvData($e) {
  $h = @{}
  try { $x = [xml]$e.ToXml(); foreach ($d in $x.Event.EventData.Data) { if ($d.Name) { $h[$d.Name] = $d.'#text' } } } catch {}
  $h
}
function Msg1($e) {
  $m = $e.Message
  if (-not $m) { $m = ($e.Properties | ForEach-Object { $_.Value }) -join ' | ' }
  ($m -replace '\s+', ' ').Trim()
}
function ToInt64($s) { try { if ("$s" -match '^0x') { [Convert]::ToInt64("$s", 16) } else { [int64]$s } } catch { 0 } }
function Clean-Lines($lines) { $lines | ForEach-Object { ($_ -replace "`0", '' -split "`r")[-1] } | Where-Object { $_.Trim() -and $_ -notmatch '\d+(\.\d+)?\s*%' } }

# Most common blue screen codes: name, category, explanation (en, it)
$BugDb = @{
  0x0A  = @('IRQL_NOT_LESS_OR_EQUAL', 'driver', 'A driver accessed invalid memory (faulty driver or unstable RAM).', 'Un driver ha avuto accesso a memoria non valida (driver difettoso o RAM instabile).')
  0x19  = @('BAD_POOL_HEADER', 'driver', 'Kernel memory corrupted, usually by a driver; sometimes RAM.', 'Memoria del kernel danneggiata, di solito da un driver; a volte dalla RAM.')
  0x1A  = @('MEMORY_MANAGEMENT', 'ram', 'Severe memory management error: faulty/unstable RAM, overclock/XMP, driver or disk.', 'Errore grave nella gestione della memoria: RAM difettosa o instabile, overclock/XMP, driver o disco.')
  0x1E  = @('KMODE_EXCEPTION_NOT_HANDLED', 'driver', 'Unhandled exception in a kernel driver.', 'Eccezione non gestita in un driver del kernel.')
  0x24  = @('NTFS_FILE_SYSTEM', 'disk', 'NTFS file system error: damaged disk or file system.', 'Errore del file system NTFS: disco o file system danneggiato.')
  0x3B  = @('SYSTEM_SERVICE_EXCEPTION', 'driver', 'Exception during a system call: often graphics driver, antivirus, anti-cheat.', 'Eccezione durante una chiamata di sistema: spesso driver video, antivirus, anti-cheat.')
  0x4E  = @('PFN_LIST_CORRUPT', 'ram', 'Memory page table corrupted: typical of faulty RAM.', 'Tabella delle pagine di memoria danneggiata: tipico di RAM difettosa.')
  0x50  = @('PAGE_FAULT_IN_NONPAGED_AREA', 'ram', 'Access to non-existent memory: RAM, driver or antivirus.', 'Accesso a memoria inesistente: RAM, driver o antivirus.')
  0x7A  = @('KERNEL_DATA_INPAGE_ERROR', 'disk', 'Data could not be read back from the page file: disk/SSD, cable or controller.', 'Impossibile rileggere i dati dal file di paging: disco/SSD, cavo o controller.')
  0x7B  = @('INACCESSIBLE_BOOT_DEVICE', 'disk', 'Boot disk not accessible.', 'Disco di avvio non accessibile.')
  0x7E  = @('SYSTEM_THREAD_EXCEPTION_NOT_HANDLED', 'driver', 'Exception in a system thread, usually a driver.', 'Eccezione in un thread di sistema, di solito un driver.')
  0x7F  = @('UNEXPECTED_KERNEL_MODE_TRAP', 'hw', 'Unexpected CPU trap: hardware, overclock or driver.', 'Interruzione inattesa della CPU: hardware, overclock o driver.')
  0x9C  = @('MACHINE_CHECK_EXCEPTION', 'hw', 'The CPU reported a hardware error.', 'La CPU ha segnalato un errore hardware.')
  0x9F  = @('DRIVER_POWER_STATE_FAILURE', 'driver', 'A driver failed to handle sleep/resume.', 'Un driver non ha gestito la sospensione o la ripresa.')
  0xA0  = @('INTERNAL_POWER_ERROR', 'driver', 'Power management error (sleep/hibernation).', 'Errore di gestione dell''alimentazione (sospensione/ibernazione).')
  0xBE  = @('ATTEMPTED_WRITE_TO_READONLY_MEMORY', 'driver', 'A driver wrote to read-only memory.', 'Un driver ha scritto in memoria di sola lettura.')
  0xC2  = @('BAD_POOL_CALLER', 'driver', 'A driver misused kernel memory.', 'Un driver ha usato male la memoria del kernel.')
  0xC4  = @('DRIVER_VERIFIER_DETECTED_VIOLATION', 'driver', 'Driver Verifier caught a faulty driver.', 'Driver Verifier ha individuato un driver difettoso.')
  0xD1  = @('DRIVER_IRQL_NOT_LESS_OR_EQUAL', 'driver', 'A driver (often network/Wi-Fi/audio) accessed invalid memory.', 'Un driver (spesso rete, Wi-Fi o audio) ha avuto accesso a memoria non valida.')
  0xEA  = @('THREAD_STUCK_IN_DEVICE_DRIVER', 'gpu', 'Graphics driver stuck.', 'Driver video bloccato.')
  0xEF  = @('CRITICAL_PROCESS_DIED', 'system', 'An essential Windows process died: system files or disk.', 'Un processo essenziale di Windows si è chiuso: file di sistema o disco.')
  0xF4  = @('CRITICAL_OBJECT_TERMINATION', 'disk', 'Critical process terminated, often due to disk read errors.', 'Processo critico terminato, spesso per errori di lettura del disco.')
  0xFC  = @('ATTEMPTED_EXECUTE_OF_NOEXECUTE_MEMORY', 'driver', 'Code executed from non-executable memory (driver or RAM).', 'Codice eseguito da memoria non eseguibile (driver o RAM).')
  0x101 = @('CLOCK_WATCHDOG_TIMEOUT', 'hw', 'A CPU core stopped responding: overclock/undervolt, BIOS, CPU, temperatures.', 'Un core della CPU ha smesso di rispondere: overclock/undervolt, BIOS, CPU, temperature.')
  0x109 = @('CRITICAL_STRUCTURE_CORRUPTION', 'ram', 'Kernel structures modified: faulty RAM or driver.', 'Strutture del kernel modificate: RAM difettosa o driver.')
  0x10E = @('VIDEO_MEMORY_MANAGEMENT_INTERNAL', 'gpu', 'Graphics driver error.', 'Errore del driver video.')
  0x113 = @('VIDEO_DXGKRNL_FATAL_ERROR', 'gpu', 'Fatal error in the graphics subsystem.', 'Errore fatale nel sottosistema grafico.')
  0x116 = @('VIDEO_TDR_FAILURE', 'gpu', 'Graphics card stopped responding and did not recover: driver, overclock, power, GPU temperature.', 'La scheda video ha smesso di rispondere e non si è ripresa: driver, overclock, alimentazione, temperatura della GPU.')
  0x117 = @('VIDEO_TDR_TIMEOUT_DETECTED', 'gpu', 'Graphics card timeout.', 'Timeout della scheda video.')
  0x119 = @('VIDEO_SCHEDULER_INTERNAL_ERROR', 'gpu', 'Video scheduler error: GPU driver.', 'Errore dello scheduler video: driver della GPU.')
  0x124 = @('WHEA_UNCORRECTABLE_ERROR', 'hw', 'Uncorrectable hardware error (CPU, RAM, motherboard, power, overclock).', 'Errore hardware non correggibile (CPU, RAM, scheda madre, alimentazione, overclock).')
  0x12B = @('FAULTY_HARDWARE_CORRUPTED_PAGE', 'ram', 'Memory page corrupted by hardware: RAM.', 'Pagina di memoria danneggiata dall''hardware: RAM.')
  0x133 = @('DPC_WATCHDOG_VIOLATION', 'driver', 'A driver blocked the system for too long: driver or SSD firmware.', 'Un driver ha bloccato il sistema troppo a lungo: driver o firmware dell''SSD.')
  0x139 = @('KERNEL_SECURITY_CHECK_FAILURE', 'driver', 'Corrupted kernel structure: driver or RAM.', 'Struttura del kernel danneggiata: driver o RAM.')
  0x13A = @('KERNEL_MODE_HEAP_CORRUPTION', 'driver', 'Kernel heap corrupted: usually a driver.', 'Heap del kernel danneggiato: di solito un driver.')
  0x141 = @('VIDEO_ENGINE_TIMEOUT_DETECTED', 'gpu', 'GPU engine timeout.', 'Timeout di un motore della GPU.')
  0x154 = @('UNEXPECTED_STORE_EXCEPTION', 'disk', 'Error in compressed memory store/disk: SSD, firmware or RAM.', 'Errore nell''archivio di memoria compressa o nel disco: SSD, firmware o RAM.')
  0x1E3 = @('INVALID_CRUNTIME_PARAMETER', 'driver', 'Invalid parameter in a kernel component.', 'Parametro non valido in un componente del kernel.')
}
$CatAction = @{
  ram    = (L 'Disable XMP/EXPO and any overclock in the BIOS; run MemTest86 from a USB stick (at least 4 passes) or "Windows Memory Diagnostic" (mdsched); if you have several RAM sticks, test them one at a time.' "Disattiva XMP/EXPO e ogni overclock nel BIOS; esegui MemTest86 da chiavetta USB (almeno 4 passaggi) o la ""Diagnostica memoria Windows"" (mdsched); se hai più banchi di RAM, provali uno alla volta.")
  driver = (L 'Update drivers from the manufacturer''s website (chipset, graphics, network/Wi-Fi, audio); uninstall third-party antivirus, overclocking/RGB/monitoring software; check the driver named by the WinDbg analysis.' "Aggiorna i driver dal sito del produttore (chipset, video, rete/Wi-Fi, audio); disinstalla antivirus di terze parti e programmi di overclock, RGB o monitoraggio; controlla il driver indicato dall'analisi WinDbg.")
  gpu    = (L 'Do a clean graphics driver reinstall (DDU in Safe Mode, then the official driver); remove GPU overclock; check GPU temperature, PCIe power cables and the power supply.' "Reinstalla da zero il driver video (DDU in modalità provvisoria, poi il driver ufficiale); togli l'overclock della GPU; controlla temperatura della GPU, cavi di alimentazione PCIe e alimentatore.")
  disk   = (L 'Check SMART status (CrystalDiskInfo), update the SSD firmware, check/replace the SATA cable, run chkdsk /f; BACK UP your data NOW.' "Controlla lo stato SMART (CrystalDiskInfo), aggiorna il firmware dell'SSD, controlla o sostituisci il cavo SATA, esegui chkdsk /f; fai SUBITO un backup dei dati.")
  hw     = (L 'Remove overclock/undervolt (CPU and RAM), update the BIOS, check CPU temperatures under load, check the power supply.' "Togli overclock/undervolt (CPU e RAM), aggiorna il BIOS, controlla le temperature della CPU sotto carico, verifica l'alimentatore.")
  system = (L 'Run "sfc /scannow" and "DISM /Online /Cleanup-Image /RestoreHealth"; also check the disk.' "Esegui ""sfc /scannow"" e ""DISM /Online /Cleanup-Image /RestoreHealth""; controlla anche il disco.")
}
$CatName = @{ ram = (L 'RAM / memory' 'RAM / memoria'); driver = 'Driver'; gpu = (L 'Graphics card' 'Scheda video'); disk = (L 'Disk / storage' 'Disco / archiviazione'); hw = (L 'Hardware (CPU/motherboard/power)' 'Hardware (CPU/scheda madre/alimentazione)'); system = (L 'System files' 'File di sistema') }
function Describe-Bug([int64]$code, [uint64]$p1) {
  if ($code -eq 0x1A -and $p1 -eq 0x3F) { return @((L 'MEMORY_MANAGEMENT (0x3F: corrupted page file page)' 'MEMORY_MANAGEMENT (0x3F: pagina del file di paging danneggiata)'), 'disk', (L 'A page read back from the page file differed from what was written: data corrupted by the disk/controller (or RAM).' 'Una pagina riletta dal file di paging era diversa da quella scritta: dati danneggiati da disco/controller (o RAM).')) }
  $d = $BugDb[[int]$code]
  if ($d) { return @($d[0], $d[1], $(if ($Lang -eq 'it') { $d[3] } else { $d[2] })) }
  @(('code 0x{0:X}' -f $code), 'driver', (L 'Less common code: see the WinDbg analysis.' "Codice meno comune: vedi l'analisi WinDbg."))
}
function Bug-Query([int64]$code, [uint64]$p1) {
  $d = $BugDb[[int]$code]; $nm = if ($d) { $d[0] } else { '' }
  $q = "BSOD 0x{0:X8} $nm" -f $code
  if ($code -eq 0x1A) { $q += (' parameter 0x{0:X}' -f $p1) }
  $q
}

# ---------------------------------------------------------------- 1. system
Step (L 'System and hardware information' 'Informazioni su sistema e hardware')
$cs = Get-CimInstance Win32_ComputerSystem
$os = Get-CimInstance Win32_OperatingSystem
$bios = Get-CimInstance Win32_BIOS
$bb = Get-CimInstance Win32_BaseBoard
$cpu = @(Get-CimInstance Win32_Processor)
$ram = @(Get-CimInstance Win32_PhysicalMemory)
$gpu = @(Get-CimInstance Win32_VideoController)
$cpuName = ($cpu | Select-Object -First 1).Name.Trim()
$isVM = ("$($cs.Manufacturer) $($cs.Model) $($bios.Manufacturer) $($bios.SMBIOSBIOSVersion)" -match 'Virtual|VMware|KVM|QEMU|Xen|VirtualBox|innotek|Bochs|Hyper-V|netcup|SeaBIOS|OVMF')
$isLaptop = [bool](Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue)
$uptime = (Get-Date) - $os.LastBootUpTime
$ubr = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion' -ErrorAction SilentlyContinue).UBR

# CPU microcode revision (Intel and AMD expose it in the registry)
$Microcode = $null
try {
  $raw = (Get-ItemProperty 'HKLM:\HARDWARE\DESCRIPTION\System\CentralProcessor\0' -ErrorAction Stop).'Update Revision'
  if ($raw -and $raw.Length -ge 4) {
    $lo = [BitConverter]::ToUInt32($raw, 0); $hi = if ($raw.Length -ge 8) { [BitConverter]::ToUInt32($raw, 4) } else { 0 }
    $Microcode = if ($hi) { $hi } else { $lo }
  }
} catch {}

$SysInfo = [ordered]@{}
$SysInfo[(L 'Computer' 'Computer')] = $env:COMPUTERNAME
$SysInfo[(L 'Manufacturer/Model' 'Produttore/Modello')] = "$($cs.Manufacturer) $($cs.Model)"
$SysInfo[(L 'Motherboard' 'Scheda madre')] = "$($bb.Manufacturer) $($bb.Product)"
$SysInfo['BIOS'] = "$($bios.Manufacturer) $($bios.SMBIOSBIOSVersion) $(L 'dated' 'del') $(if ($bios.ReleaseDate) { $bios.ReleaseDate.ToString('yyyy-MM-dd') })"
$SysInfo[(L 'Operating system' 'Sistema operativo')] = "$($os.Caption) build $($os.BuildNumber).$ubr ($($os.OSArchitecture))"
$SysInfo[(L 'Installed on' 'Installato il')] = $os.InstallDate.ToString('yyyy-MM-dd')
$SysInfo[(L 'Last boot' 'Ultimo avvio')] = "$($os.LastBootUpTime.ToString($DF)) ($(L 'up for' 'acceso da') $([int]$uptime.TotalHours) $(L 'hours' 'ore'))"
$SysInfo['CPU'] = ($cpu | Group-Object { $_.Name.Trim() } | ForEach-Object { "$(if ($_.Count -gt 1) { "$($_.Count) x " })$($_.Name) ($(($_.Group | Measure-Object NumberOfCores -Sum).Sum) core / $(($_.Group | Measure-Object NumberOfLogicalProcessors -Sum).Sum) thread)" }) -join '; '
$SysInfo['Microcode'] = $(if ($Microcode) { '0x{0:X}' -f $Microcode } else { L 'not available' 'non disponibile' })
$SysInfo[(L 'Total RAM' 'RAM totale')] = '{0:N1} GB' -f ($cs.TotalPhysicalMemory / 1GB)
$SysInfo[(L 'Graphics' 'Scheda video')] = ($gpu | ForEach-Object { "$($_.Name) - driver $($_.DriverVersion) $(L 'dated' 'del') $(if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') })" }) -join '; '
$SysInfo[(L 'Virtual machine' 'Macchina virtuale')] = $(if ($isVM) { L 'YES' 'SÌ' } else { 'no' })
$SysInfo[(L 'Laptop (battery present)' 'Portatile (batteria presente)')] = $(if ($isLaptop) { L 'yes' 'sì' } else { 'no' })
$SysInfo.GetEnumerator() | ForEach-Object { Info ("{0,-26} {1}" -f $_.Key, $_.Value) }
$RamRows = $ram | ForEach-Object {
  $o = [ordered]@{}
  $o['Slot'] = $_.DeviceLocator; $o[(L 'Manufacturer' 'Produttore')] = $_.Manufacturer; $o[(L 'Part number' 'Codice')] = "$($_.PartNumber)".Trim()
  $o['GB'] = [math]::Round($_.Capacity / 1GB, 1); $o[(L 'Type' 'Tipo')] = @{ 26 = 'DDR4'; 34 = 'DDR5'; 24 = 'DDR3' }[[int]$_.SMBIOSMemoryType]
  $o[(L 'Rated MT/s' 'MT/s nominali')] = $_.Speed; $o[(L 'Configured MT/s' 'MT/s configurati')] = $_.ConfiguredClockSpeed
  [pscustomobject]$o
}
try { systeminfo | Out-File (Join-Path $RawDir 'systeminfo.txt') -Encoding UTF8 } catch {}

if ($isVM) {
  Add-Finding 'INFO' (L 'This computer is a virtual machine' 'Questo computer è una macchina virtuale') "$(L 'Model' 'Modello'): $($cs.Manufacturer) $($cs.Model)." (L 'If the crashes point to disk or memory problems, the cause may be on the provider''s physical host: attach this report to a support ticket.' "Se i crash indicano problemi di disco o memoria, la causa può essere sull'host fisico del fornitore: allega questo report a una richiesta di assistenza.") 'sec-system' "$($cs.Manufacturer) $($cs.Model) Windows crash"
}
if ($bios.ReleaseDate -and $bios.ReleaseDate -lt (Get-Date).AddYears(-3) -and -not $isVM) {
  Add-Finding 'INFO' (L 'Old BIOS' 'BIOS datato') "$(L 'BIOS dated' 'BIOS del') $($bios.ReleaseDate.ToString('yyyy-MM-dd'))." (L 'Consider updating the BIOS from the motherboard/PC manufacturer''s website (often fixes CPU and RAM instability).' "Valuta l'aggiornamento del BIOS dal sito del produttore della scheda madre o del PC (spesso risolve instabilità di CPU e RAM).") 'sec-system' "$($bb.Manufacturer) $($bb.Product) $($cs.Model) BIOS update"
}

# Insider (preview) build
$insider = $null
try { $sh = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\WindowsSelfHost\Applicability' -ErrorAction Stop; if ($sh.BranchName -or $sh.EnablePreviewBuilds -eq 1) { $insider = "$($sh.BranchName)" } } catch {}
if ($null -ne $insider) {
  Add-Finding 'INFO' (L 'Windows Insider preview build' 'Build di anteprima di Windows Insider') "$(L 'Channel' 'Canale'): $(if ($insider) { $insider } else { '?' }); build $($os.BuildNumber).$ubr." (L 'Preview builds can contain bugs and debug code that cause instability: if the problems started after an update, consider going back to a stable (GA) release.' "Le build di anteprima possono contenere bug e codice di debug che causano instabilità: se i problemi sono iniziati dopo un aggiornamento, valuta il ritorno a una versione stabile (GA).") 'sec-system' "Windows Insider build $($os.BuildNumber) crash"
}

# Pending restart
$pendingReboot = (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending') -or (Test-Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired')
if ($pendingReboot) {
  Add-Finding 'INFO' (L 'A restart is pending' 'Un riavvio è in sospeso') (L 'Windows Update or a component installation is waiting for a restart.' "Windows Update o l'installazione di un componente sta aspettando un riavvio.") (L 'Restart the PC before drawing conclusions: half-installed drivers and updates can cause instability.' 'Riavvia il PC prima di trarre conclusioni: driver e aggiornamenti installati a metà possono causare instabilità.') 'sec-system' 'Windows pending restart RebootPending'
}

# ACPI temperatures (often not available)
$Temps = @()
try {
  $Temps = @(Get-CimInstance -Namespace root/wmi -ClassName MSAcpi_ThermalZoneTemperature -ErrorAction Stop | ForEach-Object { [pscustomobject]@{ (L 'Zone' 'Zona') = $_.InstanceName; 'C' = [math]::Round($_.CurrentTemperature / 10 - 273.15, 1) } })
} catch {}

# Laptop battery wear
$BatteryWear = $null
if ($isLaptop) {
  try {
    $design = (Get-CimInstance -Namespace root/wmi -ClassName BatteryStaticData -ErrorAction Stop | Select-Object -First 1).DesignedCapacity
    $full = (Get-CimInstance -Namespace root/wmi -ClassName BatteryFullChargedCapacity -ErrorAction Stop | Select-Object -First 1).FullChargedCapacity
    if ($design -gt 0 -and $full -gt 0) {
      $BatteryWear = [math]::Round((1 - $full / $design) * 100)
      $SysInfo[(L 'Battery wear' 'Usura batteria')] = "$BatteryWear% ($full / $design mWh)"
      if ($BatteryWear -ge 30) {
        Add-Finding $(if ($BatteryWear -ge 50) { 'MEDIUM' } else { 'INFO' }) ((L 'Battery worn: {0}% of capacity lost' 'Batteria usurata: perso il {0}% della capacità') -f $BatteryWear) "$full / $design mWh." (L 'A worn battery can make a laptop shut off suddenly under load or at low charge, even if the indicator shows charge left. Test with the charger connected; consider replacing the battery.' "Una batteria usurata può far spegnere di colpo un portatile sotto carico o con poca carica, anche se l'indicatore mostra carica residua. Prova con il caricatore collegato; valuta la sostituzione della batteria.") 'sec-system' 'laptop battery wear sudden shutdown'
      }
    }
  } catch {}
}

# ---------------------------------------------------------------- 2. platform: RAM, CPU, graphics card PCIe
Step (L 'Platform checks: RAM speed, CPU microcode, graphics card PCIe link' 'Controlli di piattaforma: velocità RAM, microcode CPU, collegamento PCIe della scheda video')

# Official RAM spec for the platform (MT/s). Above this value the RAM is overclocked (XMP/EXPO).
function Get-RamSpec($name) {
  if ($name -match 'Core\(TM\) Ultra \d+ 2\d\d') { return @{ DDR4 = 3200; DDR5 = 6400; Platform = 'Intel Core Ultra 200' } }
  if ($name -match 'i[3579]-1[34]\d{3}') { return @{ DDR4 = 3200; DDR5 = 5600; Platform = 'Intel 13/14 gen' } }
  if ($name -match 'i[3579]-12\d{3}') { return @{ DDR4 = 3200; DDR5 = 4800; Platform = 'Intel 12 gen' } }
  if ($name -match 'i[3579]-1[01]\d{3}') { return @{ DDR4 = 2933; DDR5 = 0; Platform = 'Intel 10/11 gen' } }
  if ($name -match 'Ryzen.*\b9\d{3}') { return @{ DDR4 = 0; DDR5 = 5600; Platform = 'AMD Ryzen 9000' } }
  if ($name -match 'Ryzen.*\b[78]\d{3}') { return @{ DDR4 = 0; DDR5 = 5200; Platform = 'AMD Ryzen 7000/8000' } }
  if ($name -match 'Ryzen.*\b[2-5]\d{3}') { return @{ DDR4 = 3200; DDR5 = 0; Platform = 'AMD Ryzen AM4' } }
  @{ DDR4 = 3200; DDR5 = 4800; Platform = '' }
}
$spec = Get-RamSpec $cpuName
$RamOver = $null
foreach ($m in $ram) {
  $t = @{ 26 = 'DDR4'; 34 = 'DDR5' }[[int]$m.SMBIOSMemoryType]
  if ($t -and $spec[$t] -gt 0 -and $m.ConfiguredClockSpeed -gt $spec[$t]) { $RamOver = @{ Type = $t; Speed = $m.ConfiguredClockSpeed; Spec = $spec[$t] }; break }
}
if ($RamOver) { Info ((L 'RAM: {0} at {1} MT/s, official platform spec {2} MT/s (XMP/EXPO profile active)' 'RAM: {0} a {1} MT/s, specifica ufficiale della piattaforma {2} MT/s (profilo XMP/EXPO attivo)') -f $RamOver.Type, $RamOver.Speed, $RamOver.Spec) }

# Intel 13th/14th gen desktop: "Vmin Shift" instability issue, fixed by microcode 0x12B and later
$IntelVmin = ($cpuName -match 'Intel' -and $cpuName -match 'i[579]-1[34][4-9]\d{2}(K|KF|KS|F|T)?\b' -and $cpuName -notmatch 'i[3579]-1[34]\d{3}(H|HX|U|P)\b')
if ($IntelVmin) {
  if ($null -eq $Microcode) {
    Add-Finding 'MEDIUM' (L 'Intel 13th/14th gen CPU: microcode version unknown' 'CPU Intel di 13a/14a generazione: versione del microcode sconosciuta') "$cpuName." (L 'These CPUs can degrade over time (Vmin Shift issue). Make sure the BIOS is recent (microcode 0x12B or later) and that the BIOS uses the "Intel Default Settings" power profile.' "Queste CPU possono degradarsi nel tempo (problema Vmin Shift). Assicurati che il BIOS sia recente (microcode 0x12B o successivo) e che usi il profilo di alimentazione ""Intel Default Settings"".") 'sec-system' 'Intel 13th 14th gen Vmin Shift microcode 0x12B'
  } elseif ($Microcode -lt 0x12B) {
    Add-Finding 'HIGH' ((L 'Intel 13th/14th gen CPU with outdated microcode (0x{0:X})' 'CPU Intel di 13a/14a generazione con microcode vecchio (0x{0:X})') -f $Microcode) ((L '{0}: the microcode that fixes the Vmin Shift degradation is 0x12B or later. Until it is updated the CPU can degrade and cause random crashes, WHEA errors and CLOCK_WATCHDOG_TIMEOUT.' '{0}: il microcode che corregge il degrado Vmin Shift è 0x12B o successivo. Finché non viene aggiornato la CPU può degradarsi e causare crash casuali, errori WHEA e CLOCK_WATCHDOG_TIMEOUT.') -f $cpuName) (L 'Update the BIOS from the motherboard manufacturer''s website as soon as possible, then select the "Intel Default Settings" profile. If the CPU is already unstable, Intel offers an extended warranty.' "Aggiorna il prima possibile il BIOS dal sito del produttore della scheda madre, poi seleziona il profilo ""Intel Default Settings"". Se la CPU è già instabile, Intel offre una garanzia estesa.") 'sec-system' 'Intel 13th 14th gen instability microcode 0x12B BIOS update warranty'
  } elseif ($Microcode -lt 0x12F) {
    Add-Finding 'INFO' ((L 'Intel 13th/14th gen CPU: microcode 0x{0:X}, a newer one exists' 'CPU Intel di 13a/14a generazione: microcode 0x{0:X}, ne esiste uno più recente') -f $Microcode) (L 'The main Vmin Shift fix is present (0x12B+); 0x12F adds further fixes.' 'La correzione principale del Vmin Shift è presente (0x12B o successivo); lo 0x12F aggiunge ulteriori correzioni.') (L 'Update the BIOS when convenient and keep the "Intel Default Settings" profile.' 'Aggiorna il BIOS quando ti è comodo e mantieni il profilo "Intel Default Settings".') 'sec-system' 'Intel microcode 0x12F'
  }
}

# Graphics card PCIe link (any vendor, from the device properties)
function PnpProp($id, $keys) { $h = @{}; try { Get-PnpDeviceProperty -InstanceId $id -KeyName $keys -ErrorAction Stop | ForEach-Object { $h[$_.KeyName] = $_.Data } } catch {}; $h }
$GpuLinks = @()
$nvsmi = (Get-Command nvidia-smi -ErrorAction SilentlyContinue).Source
if (-not $nvsmi -and (Test-Path "$env:windir\System32\nvidia-smi.exe")) { $nvsmi = "$env:windir\System32\nvidia-smi.exe" }
$nvData = @{}
if ($nvsmi) {
  try {
    & $nvsmi --query-gpu=name,pcie.link.gen.current,pcie.link.gen.max,pcie.link.gen.gpumax,pcie.link.gen.hostmax,pcie.link.width.current,pcie.link.width.max --format=csv,noheader,nounits 2>$null | ForEach-Object {
      $p = $_ -split ',\s*'; if ($p.Count -ge 7) { $nvData[$p[0].Trim()] = @{ Cur = $p[1]; Max = $p[2]; GpuMax = $p[3]; HostMax = $p[4]; W = $p[5]; WMax = $p[6] } }
    }
  } catch {}
}
try {
  foreach ($d in @(Get-PnpDevice -Class Display -PresentOnly -ErrorAction Stop | Where-Object { $_.InstanceId -like 'PCI\*' })) {
    $p = PnpProp $d.InstanceId @('DEVPKEY_PciDevice_CurrentLinkSpeed', 'DEVPKEY_PciDevice_MaxLinkSpeed', 'DEVPKEY_PciDevice_CurrentLinkWidth', 'DEVPKEY_PciDevice_MaxLinkWidth', 'DEVPKEY_Device_Parent')
    $cur = [int]$p['DEVPKEY_PciDevice_CurrentLinkSpeed']; $max = [int]$p['DEVPKEY_PciDevice_MaxLinkSpeed']
    $w = [int]$p['DEVPKEY_PciDevice_CurrentLinkWidth']; $wmax = [int]$p['DEVPKEY_PciDevice_MaxLinkWidth']
    if (-not $cur -and -not $w) { continue }   # integrated graphics: no external PCIe link
    $portName = ''
    if ($p['DEVPKEY_Device_Parent']) { try { $portName = (Get-PnpDevice -InstanceId $p['DEVPKEY_Device_Parent'] -ErrorAction Stop).FriendlyName } catch {} }
    $nv = $nvData[$d.FriendlyName]
    $row = [ordered]@{}
    $row[(L 'Graphics card' 'Scheda video')] = $d.FriendlyName
    $row[(L 'Current link' 'Collegamento attuale')] = "Gen$cur x$w"
    $row[(L 'Card maximum' 'Massimo della scheda')] = "Gen$max x$wmax"
    $row[(L 'Slot / host maximum' 'Massimo dello slot / host')] = $(if ($nv) { "Gen$($nv.HostMax)" } else { '?' })
    $row[(L 'Allowed now (BIOS)' 'Consentito ora (BIOS)')] = $(if ($nv) { "Gen$($nv.Max)" } else { '?' })
    $row[(L 'Port' 'Porta')] = $portName
    $row['Search'] = "$($d.FriendlyName) PCIe x$w instead of x$wmax"
    $GpuLinks += [pscustomobject]$row
    Info ("{0}: Gen{1} x{2} (max Gen{3} x{4}){5}" -f $d.FriendlyName, $cur, $w, $max, $wmax, $(if ($nv) { ", host Gen$($nv.HostMax), BIOS Gen$($nv.Max)" }))
    if ($w -and $wmax -and $w -lt $wmax -and $wmax -ge 8) {
      Add-Finding 'MEDIUM' ((L '{0} runs at PCIe x{1} instead of x{2}' '{0} lavora a PCIe x{1} invece di x{2}') -f $d.FriendlyName, $w, $wmax) (L 'The card is using fewer PCIe lanes than it supports. Causes: card in a secondary slot, lanes shared with an M.2 SSD, riser cable, card not fully seated, dirty contacts.' 'La scheda usa meno linee PCIe di quante ne supporta. Cause: scheda in uno slot secondario, linee condivise con un SSD M.2, cavo riser, scheda non inserita a fondo, contatti sporchi.') (L 'Use the first x16 slot (closest to the CPU), check the motherboard manual for lanes shared with M.2 slots, reseat the card; with a riser, try without it.' "Usa il primo slot x16 (il più vicino alla CPU), controlla nel manuale della scheda madre le linee condivise con gli slot M.2, reinserisci la scheda; con un riser, prova senza.") 'sec-platform' $row['Search']
    }
    if ($nv -and [int]$nv.Max -gt 0 -and [int]$nv.Max -lt [math]::Min([int]$nv.GpuMax, [int]$nv.HostMax)) {
      Add-Finding 'INFO' ((L '{0}: PCIe limited to Gen{1} although Gen{2} is possible' '{0}: PCIe limitato a Gen{1} anche se è possibile Gen{2}') -f $d.FriendlyName, $nv.Max, [math]::Min([int]$nv.GpuMax, [int]$nv.HostMax)) (L 'The PCIe generation was probably set manually in the BIOS.' 'La generazione PCIe è stata probabilmente impostata a mano nel BIOS.') (L 'If it was set as a stability test (WHEA/PCIe errors), leave it. Otherwise set the slot to Auto: the performance loss is small but there is no reason to keep it.' "Se è stato impostato come test di stabilità (errori WHEA/PCIe), lascialo così. Altrimenti imposta lo slot su Auto: la perdita di prestazioni è piccola, ma non c'è motivo di tenerlo.") 'sec-platform' 'PCIe slot generation BIOS Auto Gen3 Gen4'
    }
    # Very old graphics driver
    $vc = $gpu | Where-Object { $_.Name -eq $d.FriendlyName } | Select-Object -First 1
    if ($vc -and $vc.DriverDate -and $vc.DriverDate -lt (Get-Date).AddYears(-1)) {
      Add-Finding 'INFO' ((L 'Old graphics driver: {0}' 'Driver video datato: {0}') -f $d.FriendlyName) "Driver $($vc.DriverVersion) $(L 'dated' 'del') $($vc.DriverDate.ToString('yyyy-MM-dd'))." (L 'Install a recent driver from the GPU manufacturer''s website, especially if there are graphics-related crashes.' 'Installa un driver recente dal sito del produttore della GPU, soprattutto se ci sono crash legati alla grafica.') 'sec-platform' "$($d.FriendlyName) latest driver"
    }
  }
} catch { Warn "PCIe: $_" }

# ---------------------------------------------------------------- 3. disks
Step (L 'Disk health (SMART / reliability counters)' 'Salute dei dischi (SMART / contatori di affidabilità)')
$DiskRows = @()
try {
  foreach ($d in Get-PhysicalDisk | Sort-Object DeviceId) {
    $rc = $null; try { $rc = $d | Get-StorageReliabilityCounter -ErrorAction Stop } catch {}
    $o = [ordered]@{}
    $o[(L 'Disk' 'Disco')] = $d.FriendlyName; $o[(L 'Type' 'Tipo')] = "$($d.MediaType)"; $o['Bus'] = "$($d.BusType)"; $o['GB'] = [math]::Round($d.Size / 1GB)
    $o[(L 'Health' 'Salute')] = "$($d.HealthStatus)"; $o[(L 'Status' 'Stato')] = "$($d.OperationalStatus)"; $o['Firmware'] = $d.FirmwareVersion
    $o[(L 'Temp C' 'Temp C')] = $(if ($rc -and $rc.Temperature) { $rc.Temperature }); $o[(L 'Max temp C' 'Temp max C')] = $(if ($rc -and $rc.TemperatureMax) { $rc.TemperatureMax })
    $o[(L 'Wear %' 'Usura %')] = $(if ($rc) { $rc.Wear })
    $o[(L 'Uncorrected read errors' 'Errori di lettura non corretti')] = $(if ($rc) { $rc.ReadErrorsUncorrected }); $o[(L 'Uncorrected write errors' 'Errori di scrittura non corretti')] = $(if ($rc) { $rc.WriteErrorsUncorrected })
    $o[(L 'Power-on hours' 'Ore di accensione')] = $(if ($rc) { $rc.PowerOnHours })
    $o['Search'] = "$($d.FriendlyName) firmware update problems"
    $row = [pscustomobject]$o
    $DiskRows += $row
    Info ("{0} [{1} {2}] health={3} temp={4} wear={5}" -f $d.FriendlyName, $d.MediaType, $d.BusType, $d.HealthStatus, $(if ($rc) { $rc.Temperature }), $(if ($rc) { $rc.Wear }))
    if ("$($d.HealthStatus)" -and "$($d.HealthStatus)" -ne 'Healthy') { Add-Finding 'HIGH' "$(L 'Disk not healthy' 'Disco non in salute'): $($d.FriendlyName)" "$(L 'Health status' 'Stato di salute'): $($d.HealthStatus) / $($d.OperationalStatus)." (L 'Back up your data immediately and replace the disk.' 'Fai subito un backup dei dati e sostituisci il disco.') 'sec-disks' "$($d.FriendlyName) health $($d.HealthStatus)" }
    if ($rc -and $rc.ReadErrorsUncorrected -gt 0) { Add-Finding 'HIGH' "$(L 'Uncorrected read errors on disk' 'Errori di lettura non corretti sul disco') $($d.FriendlyName)" "$($rc.ReadErrorsUncorrected) $(L 'uncorrectable read errors.' 'errori di lettura non correggibili.')" $CatAction.disk 'sec-disks' "$($d.FriendlyName) uncorrectable read errors" }
    if ($rc -and $rc.Wear -ge 80) { Add-Finding 'MEDIUM' "$(L 'SSD heavily worn' 'SSD molto usurato'): $($d.FriendlyName)" "$(L 'Wear' 'Usura') $($rc.Wear)%." (L 'Plan a replacement and back up your data.' 'Pianifica la sostituzione e fai un backup dei dati.') 'sec-disks' "$($d.FriendlyName) SSD wear level" }
    if ($rc -and $rc.Temperature -ge 70) { Add-Finding 'MEDIUM' "$(L 'Hot disk' 'Disco caldo'): $($d.FriendlyName)" "$(L 'Current temperature' 'Temperatura attuale') $($rc.Temperature) C." (L 'Improve disk/SSD cooling (M.2 heatsink, airflow).' "Migliora il raffreddamento del disco/SSD (dissipatore M.2, flusso d'aria).") 'sec-disks' "$($d.FriendlyName) high temperature" }
  }
} catch { Warn "$(L 'Could not read disks' 'Impossibile leggere i dischi'): $_" }
$VolRows = @(Get-Volume -ErrorAction SilentlyContinue | Where-Object { $_.DriveLetter } | Sort-Object DriveLetter | ForEach-Object {
  $o = [ordered]@{}; $o[(L 'Drive' 'Unità')] = "$($_.DriveLetter):"; $o[(L 'Label' 'Etichetta')] = $_.FileSystemLabel; $o['FS'] = $_.FileSystem
  $o[(L 'Total GB' 'GB totali')] = [math]::Round($_.Size / 1GB, 1); $o[(L 'Free GB' 'GB liberi')] = [math]::Round($_.SizeRemaining / 1GB, 1); $o[(L 'Health' 'Salute')] = "$($_.HealthStatus)"
  [pscustomobject]$o })
$sysFree = (Get-Volume -DriveLetter $env:SystemDrive[0] -ErrorAction SilentlyContinue).SizeRemaining / 1GB
if ($sysFree -and $sysFree -lt 10) { Add-Finding 'MEDIUM' "$(L 'Low free space on' 'Poco spazio libero su') $env:SystemDrive" ((L 'Only {0:N1} GB free.' 'Solo {0:N1} GB liberi.') -f $sysFree) (L 'Free up space: with too little space Windows cannot grow the page file or write crash dumps.' 'Libera spazio: con troppo poco spazio Windows non può ingrandire il file di paging né scrivere i dump dei crash.') 'sec-disks' 'Windows low disk space crash dump page file' }

# ---------------------------------------------------------------- 4. dumps / power
Step (L 'Crash dump, page file and power configuration' 'Configurazione di dump, file di paging e alimentazione')
$cc = Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\CrashControl' -ErrorAction SilentlyContinue
$dumpType = @{ 0 = (L 'none' 'nessuno'); 1 = (L 'complete' 'completo'); 2 = 'kernel'; 3 = (L 'small (minidump)' 'piccolo (minidump)'); 7 = (L 'automatic' 'automatico') }[[int]$cc.CrashDumpEnabled]
$mdDir = [Environment]::ExpandEnvironmentVariables($(if ($cc.MinidumpDir) { $cc.MinidumpDir } else { '%SystemRoot%\Minidump' }))
$memDmp = [Environment]::ExpandEnvironmentVariables($(if ($cc.DumpFile) { $cc.DumpFile } else { '%SystemRoot%\MEMORY.DMP' }))
$pf = @(Get-CimInstance Win32_PageFileUsage -ErrorAction SilentlyContinue)
$fastStart = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Session Manager\Power' -ErrorAction SilentlyContinue).HiberbootEnabled
$scheme = (powercfg /getactivescheme) -join ' '
$ConfRows = [ordered]@{}
$ConfRows[(L 'Dump type' 'Tipo di dump')] = $dumpType
$ConfRows[(L 'Auto restart on BSOD' 'Riavvio automatico dopo BSOD')] = $(if ($cc.AutoReboot -eq 0) { 'no' } else { L 'yes' 'sì' })
$ConfRows[(L 'Minidump folder' 'Cartella minidump')] = $mdDir
$ConfRows[(L 'Page file' 'File di paging')] = $(if ($pf) { ($pf | ForEach-Object { "$($_.Name) ($($_.AllocatedBaseSize) MB)" }) -join '; ' } else { L 'NONE' 'NESSUNO' })
$ConfRows[(L 'Fast startup' 'Avvio rapido')] = $(if ($fastStart -eq 1) { L 'enabled' 'attivo' } else { L 'disabled' 'disattivato' })
$ConfRows[(L 'Power plan' 'Piano energetico')] = ($scheme -replace '^.*?:\s*', '')
$ConfRows.GetEnumerator() | ForEach-Object { Info ("{0,-30} {1}" -f $_.Key, $_.Value) }
if ([int]$cc.CrashDumpEnabled -eq 0) { Add-Finding 'MEDIUM' (L 'Crash dump creation is disabled' 'La creazione dei dump è disattivata') (L 'Windows does not save any information about blue screens.' 'Windows non salva nessuna informazione sulle schermate blu.') (L 'Control Panel > System > Advanced system settings > Startup and Recovery: set "Automatic memory dump".' 'Pannello di controllo > Sistema > Impostazioni di sistema avanzate > Avvio e ripristino: imposta "Dump automatico della memoria".') 'sec-system' 'enable automatic memory dump Windows' }
if (-not $pf) { Add-Finding 'MEDIUM' (L 'No page file' 'Nessun file di paging') (L 'Without a page file Windows usually cannot save blue screen dumps.' 'Senza file di paging Windows di solito non riesce a salvare i dump delle schermate blu.') (L 'Re-enable a "System managed" page file on drive C:.' 'Riattiva un file di paging "Gestito dal sistema" sull''unità C:.') 'sec-system' 'no page file crash dump not created' }
if ($isLaptop) { try { powercfg /batteryreport /output (Join-Path $RawDir 'battery-report.html') | Out-Null; Info (L 'Battery report saved.' 'Report della batteria salvato.') } catch {} }

# ---------------------------------------------------------------- 5. events
Step ((L 'Reading event logs for the last {0} days' 'Lettura dei registri eventi degli ultimi {0} giorni') -f $Days)
$sysErr  = Get-Events @{ LogName = 'System'; Level = 1, 2, 3; StartTime = $since } 8000
$sysLife = Get-Events @{ LogName = 'System'; Id = 41, 42, 1074, 6005, 6006, 6008, 1001; StartTime = $since } 3000
$appWer  = Get-Events @{ LogName = 'Application'; ProviderName = 'Windows Error Reporting'; Id = 1001; StartTime = $since } 3000
$appErr  = Get-Events @{ LogName = 'Application'; ProviderName = 'Application Error'; Id = 1000; StartTime = $since } 3000
Info ((L 'Events read: system(errors/warnings)={0}, startup/shutdown={1}, WER={2}, app crashes={3}' 'Eventi letti: sistema (errori/avvisi)={0}, avvio/arresto={1}, WER={2}, crash delle app={3}') -f $sysErr.Count, $sysLife.Count, $appWer.Count, $appErr.Count)
foreach ($log in @($EventReadErrors.Keys)) {
  Warn ((L 'Event log "{0}" not read: {1}' 'Registro eventi "{0}" non letto: {1}') -f $log, $EventReadErrors[$log])
  Add-Finding 'HIGH' ((L 'The "{0}" event log could not be read' 'Il registro eventi "{0}" non è stato letto') -f $log) ((L 'Error: {0}. The events of this log are missing or incomplete: a count of zero does not mean there were no problems.' 'Errore: {0}. Gli eventi di questo registro mancano o sono incompleti: un conteggio a zero non significa che non ci siano stati problemi.') -f $EventReadErrors[$log]) (L 'Run the analysis again as administrator and check that the "Windows Event Log" service is running.' 'Ripeti l''analisi come amministratore e controlla che il servizio "Registro eventi di Windows" sia in esecuzione.')
}

$kp41 = @($sysLife | Where-Object { $_.Id -eq 41 -and $_.ProviderName -eq 'Microsoft-Windows-Kernel-Power' })
$ev6008 = @($sysLife | Where-Object { $_.Id -eq 6008 })
$bug1001 = @($sysLife | Where-Object { $_.Id -eq 1001 -and $_.ProviderName -match 'WER-SystemErrorReporting|BugCheck' })
$ev1074 = @($sysLife | Where-Object { $_.Id -eq 1074 })
$sleep42 = @($sysLife | Where-Object { $_.Id -eq 42 -and $_.ProviderName -eq 'Microsoft-Windows-Kernel-Power' })

# Blue screens from event 1001
$BsodRows = foreach ($e in $bug1001) {
  $m = Msg1 $e
  $code = 0; $p = @(0, 0, 0, 0)
  if ($m -match '0x([0-9a-fA-F]{8,16})\s*\(0x([0-9a-fA-F]+),\s*0x([0-9a-fA-F]+),\s*0x([0-9a-fA-F]+),\s*0x([0-9a-fA-F]+)\)') {
    $code = [Convert]::ToInt64($matches[1], 16); $p = @([Convert]::ToUInt64($matches[2], 16), [Convert]::ToUInt64($matches[3], 16), [Convert]::ToUInt64($matches[4], 16), [Convert]::ToUInt64($matches[5], 16))
  }
  $d = Describe-Bug $code $p[0]
  [pscustomobject]@{ When = $e.TimeCreated; Code = ('0x{0:X}' -f $code); Name = $d[0]; Category = $d[1]; Explanation = $d[2]; Parameters = ($p | ForEach-Object { '0x{0:X}' -f $_ }) -join ', '; Dump = $(if ($m -match '([A-Z]:\\[^\s]+\.dmp)') { $matches[1] } else { '' }); Query = (Bug-Query $code $p[0]) }
}
$BsodRows = @($BsodRows | Sort-Object When -Descending)

# Interpreting Kernel-Power 41 events
$Kp41Rows = foreach ($e in $kp41) {
  $d = EvData $e
  $code = ToInt64 $d.BugcheckCode
  $bsodNear = $bug1001 | Where-Object { [math]::Abs(($_.TimeCreated - $e.TimeCreated).TotalMinutes) -lt 15 } | Select-Object -First 1
  $type =
    if ($code -ne 0 -or $bsodNear) { 'BSOD' }
    elseif ("$($d.LongPowerButtonPressDetected)" -eq 'true' -or (ToInt64 $d.PowerButtonTimestamp) -ne 0) { 'BUTTON' }
    elseif ((ToInt64 $d.SleepInProgress) -ne 0) { 'SLEEP' }
    else { 'SUDDEN' }
  $prev = $ev6008 | Where-Object { [math]::Abs(($_.TimeCreated - $e.TimeCreated).TotalMinutes) -lt 15 } | Select-Object -First 1
  [pscustomobject]@{ Reboot = $e.TimeCreated; Type = $type; Code = $(if ($code) { '0x{0:X}' -f $code } else { '' }); Shutdown = $(if ($prev) { (Msg1 $prev) } else { '' }) }
}
$Kp41Rows = @($Kp41Rows)
$nBsod = @($Kp41Rows | Where-Object Type -eq 'BSOD').Count
$nBtn = @($Kp41Rows | Where-Object Type -eq 'BUTTON').Count
$nSleep = @($Kp41Rows | Where-Object Type -eq 'SLEEP').Count
$nHard = @($Kp41Rows | Where-Object Type -eq 'SUDDEN').Count
Info ((L 'Unexpected shutdowns: {0}  (blue screen: {1}, sudden without BSOD: {2}, power button held: {3}, during sleep: {4})' 'Spegnimenti imprevisti: {0}  (schermata blu: {1}, improvvisi senza BSOD: {2}, tasto tenuto premuto: {3}, durante la sospensione: {4})') -f $Kp41Rows.Count, $nBsod, $nHard, $nBtn, $nSleep)
Info ((L 'Blue screens logged: {0}' 'Schermate blu registrate: {0}') -f $BsodRows.Count)

if ($nHard -gt 0) {
  Add-Finding $(if ($nHard -ge 2) { 'HIGH' } else { 'MEDIUM' }) ((L '{0} sudden shutdowns WITHOUT a blue screen' '{0} spegnimenti improvvisi SENZA schermata blu') -f $nHard) `
    $(if ($isLaptop) { L 'The PC turned off instantly and Windows could not log any error: as if the power was cut. On a laptop the usual suspects are the battery, the charger and overheating.' "Il PC si è spento di colpo e Windows non ha potuto registrare nessun errore: come se fosse mancata la corrente. Su un portatile i sospettati principali sono batteria, caricatore e surriscaldamento." } else { L 'The PC turned off instantly and Windows could not log any error: as if the power was cut. Typical causes: faulty or undersized power supply, overheating (CPU/GPU), wall socket/power strip/UPS problems, motherboard, power cable.' "Il PC si è spento di colpo e Windows non ha potuto registrare nessun errore: come se fosse mancata la corrente. Cause tipiche: alimentatore difettoso o sottodimensionato, surriscaldamento (CPU/GPU), presa, ciabatta o UPS, scheda madre, cavo di alimentazione." }) `
    (L 'Check temperatures under load (HWiNFO64 or HWMonitor), clean out dust and make sure the fans spin; plug the PC directly into the wall; note whether it happens while gaming or under load (points to PSU/GPU); if possible try another power supply.' "Controlla le temperature sotto carico (HWiNFO64 o HWMonitor), togli la polvere e verifica che le ventole girino; collega il PC direttamente alla presa a muro; nota se succede mentre giochi o sotto carico (indica alimentatore o GPU); se puoi, prova un altro alimentatore.") `
    'crash' 'PC turns off suddenly no blue screen Kernel-Power 41 BugcheckCode 0'
}
if ($nBtn -gt 0) {
  Add-Finding 'MEDIUM' ((L '{0} forced shutdowns with the power button' '{0} spegnimenti forzati col tasto di accensione') -f $nBtn) (L 'Windows recorded the power button being held down: usually the PC was frozen (stuck/black screen) and someone turned it off by hand.' 'Windows ha registrato il tasto di accensione tenuto premuto: di solito il PC era bloccato (schermo fermo o nero) ed è stato spento a mano.') (L 'Full freezes are often caused by graphics drivers, unstable RAM or overheating: see the other findings in this report.' 'I blocchi totali sono spesso causati da driver video, RAM instabile o surriscaldamento: guarda gli altri risultati di questo report.') 'crash' 'Windows PC freezes completely have to hold power button'
}
if ($nSleep -gt 0) {
  Add-Finding 'MEDIUM' ((L '{0} crashes during sleep/hibernation' '{0} crash durante sospensione/ibernazione') -f $nSleep) (L 'The problem happens when entering or resuming from sleep.' "Il problema si verifica entrando o uscendo dalla sospensione.") (L 'As a test, disable "Fast startup" and hybrid sleep; update chipset/graphics drivers and BIOS.' 'Come prova, disattiva "Avvio rapido" e la sospensione ibrida; aggiorna driver del chipset, driver video e BIOS.') 'crash' 'Kernel-Power 41 SleepInProgress crash on sleep resume'
}
if ($sleep42.Count -gt 0 -and $Kp41Rows.Count -eq 0) {
  Add-Finding 'INFO' ((L 'The PC went to sleep {0} times' 'Il PC è andato in sospensione {0} volte') -f $sleep42.Count) (L 'No unexpected shutdowns were logged: if the PC "turns off", it may actually be going to sleep.' 'Non è stato registrato nessuno spegnimento imprevisto: se il PC "si spegne", forse sta solo andando in sospensione.') (L 'Check Settings > System > Power: sleep timeout and power button action.' 'Controlla Impostazioni > Sistema > Alimentazione: tempo di sospensione e azione del tasto di accensione.') '' 'Windows goes to sleep by itself'
}

$byCat = $BsodRows | Group-Object Category | Sort-Object Count -Descending
foreach ($g in $byCat) {
  $codes = ($g.Group | Group-Object Code | ForEach-Object { "$($_.Name) $(($_.Group[0]).Name) x$($_.Count)" }) -join '; '
  Add-Finding $(if ($g.Count -ge 2) { 'HIGH' } else { 'MEDIUM' }) ((L '{0} blue screen(s) of type: {1}' '{0} schermate blu di tipo: {1}') -f $g.Count, $CatName[$g.Name]) "$codes. $(($g.Group[0]).Explanation)" $CatAction[$g.Name] 'bsod' ($g.Group[0]).Query
}

# Other relevant system events
$rules = @(
  @{ K = 'whea';     F = { $_.ProviderName -eq 'Microsoft-Windows-WHEA-Logger' } }
  @{ K = 'disk';     F = { $_.ProviderName -match '^(disk|stornvme|storahci|nvme|iaStor\w*|iaVROC|amdsata|amd_sata|secnvme|vioscsi|viostor|LSI_\w+|partmgr|atapi|uaspstor|USBSTOR)$' -and $_.Id -in 7, 11, 15, 51, 52, 129, 153, 154, 157 } }
  @{ K = 'ntfs';     F = { $_.ProviderName -match '^(Ntfs|Microsoft-Windows-Ntfs)$' -and $_.Id -in 55, 98, 130, 137, 140, 141 } }
  @{ K = 'gpu';      F = { ($_.ProviderName -eq 'Display' -and $_.Id -eq 4101) -or $_.ProviderName -match '^(nvlddmkm|amdkmdag|amdwddmg|igfx|igfxn|dxgkrnl)$' } }
  @{ K = 'thermal';  F = { ($_.ProviderName -eq 'Microsoft-Windows-Kernel-Processor-Power' -and $_.Id -eq 37) -or ($_.ProviderName -match 'Kernel-Power|ACPI' -and (Msg1 $_) -match 'therm') } }
  @{ K = 'dumpfail'; F = { ($_.ProviderName -eq 'volmgr' -and $_.Id -in 45, 46, 49, 161) -or ($_.ProviderName -match 'Kernel-Dump') } }
  @{ K = 'memory';   F = { $_.ProviderName -eq 'Microsoft-Windows-Resource-Exhaustion-Detector' } }
)
$matched = @{}
$EvStats = foreach ($r in $rules) {
  $list = @($sysErr | Where-Object $r.F)
  foreach ($e in $list) { $matched[$e.RecordId] = $true }
  [pscustomobject]@{ Key = $r.K; Count = $list.Count; Latest = $(if ($list) { $list[0].TimeCreated }); Example = $(if ($list) { (Msg1 $list[0]) }); Events = $list }
}
$EvStats = @($EvStats)
function St($k) { $EvStats | Where-Object Key -eq $k }
function FirstQ($k) { $e = (St $k).Events | Select-Object -First 1; if ($e) { "$($e.ProviderName) event ID $($e.Id)" } }

# WHEA: decoded by device (PCIe ports with the device attached to them) and by error type
$PcieBits = [ordered]@{
  0x1    = @('Receiver error (signal quality on the physical link)', 'Errore del ricevitore (qualità del segnale sul collegamento fisico)')
  0x40   = @('Bad TLP (corrupted data packet)', 'TLP errato (pacchetto di dati danneggiato)')
  0x80   = @('Bad DLLP (corrupted link packet)', 'DLLP errato (pacchetto di collegamento danneggiato)')
  0x100  = @('Replay number rollover (too many retransmissions)', 'Troppe ritrasmissioni (replay rollover)')
  0x1000 = @('Replay timer timeout (retransmission)', 'Timeout di ritrasmissione (replay timer)')
  0x2000 = @('Advisory non-fatal error', 'Errore non fatale segnalato')
  0x4000 = @('Corrected internal error', 'Errore interno corretto')
  0x8000 = @('Header log overflow', 'Overflow del registro intestazioni')
}
$WheaRows = @()
$wheaEv = @((St 'whea').Events)
if ($wheaEv.Count) {
  $groups = @{}
  foreach ($e in $wheaEv) {
    $d = EvData $e
    $dev = "$($d.PrimaryDeviceName)"
    $src = [int](ToInt64 $d.ErrorSource)
    $key = if ($dev) { $dev } else { "src$src" }
    if (-not $groups[$key]) { $groups[$key] = @{ Dev = $dev; Src = $src; Corrected = 0; Fatal = 0; Bits = 0; Latest = $e.TimeCreated; First = $e.TimeCreated } }
    $g = $groups[$key]
    if ($e.Level -eq 3 -or $e.Id -in 17, 19, 47) { $g.Corrected++ } else { $g.Fatal++ }
    $g.Bits = $g.Bits -bor (ToInt64 $d.CorrectableErrorStatus)
    if ($e.TimeCreated -gt $g.Latest) { $g.Latest = $e.TimeCreated }
    if ($e.TimeCreated -lt $g.First) { $g.First = $e.TimeCreated }
  }
  $pnp = @(Get-PnpDevice -PresentOnly -ErrorAction SilentlyContinue)
  foreach ($g in $groups.Values) {
    $name = ''; $children = @()
    if ($g.Dev) {
      $match = $pnp | Where-Object { $_.InstanceId -like "$($g.Dev)*" } | Select-Object -First 1
      if ($match) {
        $name = $match.FriendlyName
        $kids = (PnpProp $match.InstanceId @('DEVPKEY_Device_Children'))['DEVPKEY_Device_Children']
        foreach ($k in @($kids)) { $c = $pnp | Where-Object InstanceId -eq $k | Select-Object -First 1; if ($c -and $c.FriendlyName) { $children += $c.FriendlyName } }
      }
    }
    $srcName = switch ($g.Src) { 0 { L 'CPU (machine check)' 'CPU (machine check)' } 1 { L 'CPU/memory (corrected machine check)' 'CPU/memoria (machine check corretto)' } 2 { L 'CPU/platform (corrected)' 'CPU/piattaforma (corretto)' } 4 { 'PCI Express' } default { L 'other' 'altro' } }
    $bitsTxt = (($PcieBits.Keys | Where-Object { $g.Bits -band $_ }) | ForEach-Object { if ($Lang -eq 'it') { $PcieBits[$_][1] } else { $PcieBits[$_][0] } }) -join '; '
    $o = [ordered]@{}
    $o[(L 'Source' 'Origine')] = $srcName
    $o[(L 'Device' 'Dispositivo')] = $(if ($name) { $name } elseif ($g.Dev) { $g.Dev } else { '-' })
    $o[(L 'Connected devices' 'Dispositivi collegati')] = ($children | Select-Object -Unique) -join ', '
    $o[(L 'Corrected' 'Corretti')] = $g.Corrected; $o[(L 'Fatal' 'Fatali')] = $g.Fatal
    $o[(L 'Error type' 'Tipo di errore')] = $bitsTxt
    $o[(L 'First' 'Primo')] = $g.First; $o[(L 'Latest' 'Ultimo')] = $g.Latest
    $o['Search'] = $(if ($g.Src -eq 4) { "WHEA-Logger 17 PCI Express Root Port $($g.Dev -replace '&SUBSYS.*', '') corrected error" } else { 'WHEA-Logger machine check error' })
    $WheaRows += [pscustomobject]$o
    $tot = $g.Corrected + $g.Fatal
    $who = if ($children) { "$name ($(L 'connected' 'collegato'): $(($children | Select-Object -Unique) -join ', '))" } elseif ($name) { $name } else { $srcName }
    if ($g.Src -eq 4) {
      $act = if ($g.Bits -band 0x1) { L 'Receiver errors mean the electrical signal on the PCIe link is degraded. In order: reseat the card and its power cable, remove any riser cable, clean the slot, try a lower PCIe generation in the BIOS (e.g. Gen3) as a test, update BIOS and chipset drivers.' "Gli errori del ricevitore indicano che il segnale elettrico sul collegamento PCIe è degradato. In ordine: reinserisci la scheda e il suo cavo di alimentazione, togli eventuali cavi riser, pulisci lo slot, prova come test una generazione PCIe più bassa nel BIOS (es. Gen3), aggiorna BIOS e driver del chipset." } else { L 'Reseat the device, update BIOS and chipset drivers; if the errors continue, try a lower PCIe generation in the BIOS as a test.' 'Reinserisci il dispositivo, aggiorna BIOS e driver del chipset; se gli errori continuano, prova come test una generazione PCIe più bassa nel BIOS.' }
      Add-Finding $(if ($g.Fatal) { 'HIGH' } elseif ($g.Corrected -ge 5) { 'MEDIUM' } else { 'INFO' }) ((L '{0} PCIe errors on {1}' '{0} errori PCIe su {1}') -f $tot, $who) "$(if ($g.Fatal) { "$($g.Fatal) $(L 'fatal' 'fatali'), " })$($g.Corrected) $(L 'corrected by the hardware' "corretti dall'hardware"). $(if ($bitsTxt) { "$(L 'Type' 'Tipo'): $bitsTxt. " })$(L 'Corrected errors do not crash the PC by themselves, but they show the link is not clean and often come before driver resets and freezes.' 'Gli errori corretti da soli non fanno crashare il PC, ma indicano che il collegamento non è pulito e spesso precedono reset del driver e blocchi.')" $act 'whea' $o['Search']
    } else {
      Add-Finding 'HIGH' ((L '{0} WHEA hardware errors from {1}' '{0} errori hardware WHEA da {1}') -f $tot, $srcName) "$(L 'Example' 'Esempio'): $((St 'whea').Example)" "$($CatAction.hw)$(if ($IntelVmin) { L ' This CPU belongs to the Intel 13th/14th gen family affected by Vmin Shift: check the microcode finding.' ' Questa CPU appartiene alla famiglia Intel 13a/14a generazione colpita dal Vmin Shift: vedi il risultato sul microcode.' })" 'whea' 'WHEA-Logger machine check error'
    }
  }
}

# Disk: bad blocks and predicted failures are serious; isolated resets or retries are not
$s = St 'disk'
if ($s.Count) {
  $bad = @($s.Events | Where-Object { $_.Id -in 7, 52 }).Count
  $ctrl = @($s.Events | Where-Object { $_.Id -in 11, 51 }).Count
  $sevD = if ($bad -or $ctrl -ge 3) { 'HIGH' } elseif ($s.Count -ge 5) { 'MEDIUM' } else { 'INFO' }
  $byId = ($s.Events | Group-Object ProviderName, Id | ForEach-Object { "$($_.Name -replace ', ', ' ') x$($_.Count)" }) -join '; '
  $what = if ($sevD -eq 'INFO') { L 'Isolated controller resets or retries: they can happen when a disk is slow to wake up or during a system hang, and are not a problem by themselves if they do not repeat.' 'Reset o ritentativi isolati del controller: possono capitare quando un disco tarda a risvegliarsi o durante un blocco del sistema, e da soli non sono un problema se non si ripetono.' } else { "$(L 'Example' 'Esempio'): $($s.Example)" }
  Add-Finding $sevD ((L '{0} disk/controller errors' '{0} errori di disco/controller') -f $s.Count) "$byId. $what" $(if ($sevD -eq 'INFO') { L 'Keep an eye on them: if they become frequent, check the disk SMART status and its cable.' 'Tienili d''occhio: se diventano frequenti, controlla lo stato SMART del disco e il suo cavo.' } else { $CatAction.disk }) 'disk' (FirstQ 'disk')
}
$s = St 'ntfs'; if ($s.Count) { Add-Finding 'MEDIUM' ((L '{0} NTFS corruption events' '{0} eventi di danneggiamento NTFS') -f $s.Count) "$(L 'The file system found damaged structures (a consequence of hard power-offs, or of a disk/RAM corrupting data). Example' 'Il file system ha trovato strutture danneggiate (conseguenza di spegnimenti bruschi, oppure di disco/RAM che danneggiano i dati). Esempio'): $($s.Example)" (L 'Run "chkdsk C: /f" (requires a restart); if corruption keeps coming back without hard power-offs, suspect the disk or RAM.' 'Esegui "chkdsk C: /f" (richiede un riavvio); se il danneggiamento si ripresenta senza spegnimenti bruschi, sospetta il disco o la RAM.') 'ntfs' (FirstQ 'ntfs') }
$s = St 'gpu'; if ($s.Count) { Add-Finding 'MEDIUM' ((L '{0} graphics driver problems' '{0} problemi del driver video') -f $s.Count) "$(L 'Example' 'Esempio'): $($s.Example)" $CatAction.gpu 'gpu' (FirstQ 'gpu') }
# Heat / CPU throttling. Event 37 is written once per CPU thread:
# group it into episodes (events less than 2 minutes apart) and look at the type of limit.
$ThermalEpisodes = @()
$s = St 'thermal'
if ($s.Count) {
  $cur = $null
  foreach ($e in ($s.Events | Sort-Object TimeCreated)) {
    $d = if ($e.Id -eq 37) { EvData $e } else { @{} }
    if (-not $cur -or ($e.TimeCreated - $cur.Last).TotalSeconds -gt 120) {
      $cur = [pscustomobject]@{ Start = $e.TimeCreated; Last = $e.TimeCreated; Threads = 0; Duration = 0; Thermal = $false; Other = $false; Example = (Msg1 $e) }
      $ThermalEpisodes += $cur
    }
    $cur.Last = $e.TimeCreated; $cur.Threads++
    if ($e.Id -eq 37) {
      $cur.Duration = [math]::Max($cur.Duration, [int](ToInt64 $d.CapDurationInSeconds))
      if ((ToInt64 $d.TpcChanges) -gt 0) { $cur.Thermal = $true }
    } else { $cur.Other = $true }
  }
  $nEp = $ThermalEpisodes.Count
  $longest = ($ThermalEpisodes | Measure-Object Duration -Maximum).Maximum
  $hot = @($ThermalEpisodes | Where-Object { $_.Thermal -or $_.Other }).Count
  if ($hot) {
    Add-Finding 'HIGH' ((L '{0} episodes of thermal throttling of the CPU' '{0} episodi di rallentamento termico della CPU') -f $hot) (L 'The firmware throttled the CPU for temperature reasons (T-states) or reported a thermal condition: typical of overheating or power delivery problems (VRM/PSU/charger).' "Il firmware ha rallentato la CPU per motivi di temperatura (T-state) o ha segnalato una condizione termica: tipico di surriscaldamento o problemi di alimentazione (VRM, alimentatore, caricatore).") (L 'Check CPU temperatures under load (HWiNFO64), thermal paste and cooler, dust and fans; on a laptop use the original charger.' 'Controlla le temperature della CPU sotto carico (HWiNFO64), pasta termica e dissipatore, polvere e ventole; su un portatile usa il caricatore originale.') 'thermal' (FirstQ 'thermal')
  } else {
    $sevT = if ($longest -ge 300 -or $nEp -ge 60) { 'MEDIUM' } else { 'INFO' }
    Add-Finding $sevT ((L 'CPU speed limited by the firmware: {0} episodes, longest {1} s' 'Velocità della CPU limitata dal firmware: {0} episodi, il più lungo {1} s') -f $nEp, $longest) ((L '{0} events, one per CPU thread. These are performance/power limits applied by the BIOS (not temperature throttling): common on recent Intel CPUs when power limits or the "Intel Default Settings" profile kick in, usually harmless if short.' '{0} eventi, uno per ogni thread della CPU. Sono limiti di prestazioni/potenza applicati dal BIOS (non rallentamenti per temperatura): comuni sulle CPU Intel recenti quando intervengono i limiti di potenza o il profilo "Intel Default Settings", di solito innocui se brevi.') -f $s.Count) (L 'No action needed if episodes are short and performance is fine. If they last minutes or happen under load with stutters, check CPU temperatures and the BIOS power limits.' 'Nessuna azione se gli episodi sono brevi e le prestazioni vanno bene. Se durano minuti o capitano sotto carico con scatti, controlla le temperature della CPU e i limiti di potenza nel BIOS.') 'thermal' 'Kernel-Processor-Power event 37 speed limited by system firmware'
  }
}
$s = St 'dumpfail'; if ($s.Count) { Add-Finding 'INFO' (L 'Windows failed to save some crash dumps' 'Windows non è riuscito a salvare alcuni dump') "$(L 'Example' 'Esempio'): $($s.Example)" (L 'Keep a page file on C: and enough free space.' 'Mantieni un file di paging su C: e abbastanza spazio libero.') 'dumpfail' (FirstQ 'dumpfail') }
$s = St 'memory'; if ($s.Count) { Add-Finding 'MEDIUM' (L 'Memory exhausted' 'Memoria esaurita') "$(L 'Example' 'Esempio'): $($s.Example)" (L 'Close memory-hungry programs or increase the page file.' 'Chiudi i programmi che usano molta memoria o aumenta il file di paging.') 'memory' 'Resource-Exhaustion-Detector 2004 low virtual memory' }

# RAM above spec: more serious if there are already matching symptoms
if ($RamOver) {
  $ramBsod = @($BsodRows | Where-Object { $_.Category -in 'ram', 'hw' }).Count
  $sym = $ramBsod + @($WheaRows | Where-Object { $_.((L 'Source' 'Origine')) -ne 'PCI Express' }).Count
  Add-Finding $(if ($sym) { 'MEDIUM' } else { 'INFO' }) ((L 'RAM overclocked: {0} at {1} MT/s (official spec {2})' 'RAM in overclock: {0} a {1} MT/s (specifica ufficiale {2})') -f $RamOver.Type, $RamOver.Speed, $RamOver.Spec) ((L 'An XMP/EXPO profile runs the memory beyond what the {0} platform guarantees. It is usually stable, but it is the first suspect for memory errors.{1}' 'Un profilo XMP/EXPO fa lavorare la memoria oltre quanto la piattaforma {0} garantisce. Di solito è stabile, ma è il primo sospettato per gli errori di memoria.{1}') -f $(if ($spec.Platform) { $spec.Platform } else { 'CPU' }), $(if ($sym) { L ' There are memory/hardware related crashes in this report.' ' In questo report ci sono crash legati a memoria o hardware.' } else { '' })) (L 'If you have memory-related blue screens or WHEA errors, disable XMP/EXPO in the BIOS as a test and see whether they stop.' 'Se hai schermate blu legate alla memoria o errori WHEA, disattiva XMP/EXPO nel BIOS come prova e verifica se spariscono.') 'sec-system' "$($RamOver.Type) $($RamOver.Speed) XMP instability $cpuName"
}

# Planned restarts (not crashes)
$Plan = foreach ($e in $ev1074) { $d = $e.Properties; [pscustomobject]@{ When = $e.TimeCreated; Process = "$($d[0].Value)"; Exe = [IO.Path]::GetFileName(([string]$d[0].Value -replace '\s*\([^)]*\)\s*$', '')); Reason = "$($d[2].Value)"; Type = "$($d[4].Value)"; User = "$($d[6].Value)" } }
$Plan = @($Plan)
$updPlan = @($Plan | Where-Object { $_.Process -match 'TrustedInstaller|MoUsoCoreWorker|usoclient|wuauclt|svchost' })
if ($updPlan.Count) { Add-Finding 'INFO' ((L '{0} restarts planned by Windows Update/system' '{0} riavvii pianificati da Windows Update o dal sistema') -f $updPlan.Count) (L 'These are NOT crashes: Windows restarted to install updates.' 'NON sono crash: Windows si è riavviato per installare aggiornamenti.') (L 'Set "Active hours" in Windows Update if restarts happen while you are using the PC.' 'Imposta l''"Orario di attività" in Windows Update se i riavvii avvengono mentre usi il PC.') 'planned' 'Windows Update restarts automatically active hours' }

# LiveKernelEvent (hardware/driver hangs without a BSOD) from Windows Error Reporting.
# WER resends queued reports many times: keep only the first occurrence of each signature.
$seenSig = @{}
$Live = foreach ($e in ($appWer | Sort-Object TimeCreated)) {
  $p = $e.Properties
  if ($p.Count -gt 5 -and "$($p[2].Value)" -match '^(LiveKernelEvent|WHEA.*)$') {
    $sig = "$($p[2].Value)|" + ((@(5..[Math]::Min(14, $p.Count - 1)) | ForEach-Object { "$($p[$_].Value)" }) -join '|')
    if ($seenSig[$sig]) { continue }
    $seenSig[$sig] = $true
    [pscustomobject]@{ When = $e.TimeCreated; Event = "$($p[2].Value)"; Code = "$($p[5].Value)"; Raw = $e }
  }
}
$Live = @($Live | Sort-Object When -Descending)
$liveGpu = @($Live | Where-Object { $_.Code -match '^(141|117|1a8|1b8|113|116)$' })
if ($liveGpu.Count) { Add-Finding 'MEDIUM' ((L '{0} recovered graphics card hangs (LiveKernelEvent)' '{0} blocchi della scheda video recuperati (LiveKernelEvent)') -f $liveGpu.Count) "$(L 'Codes' 'Codici'): $((($liveGpu | Group-Object Code) | ForEach-Object { "$($_.Name) x$($_.Count)" }) -join ', ')." $CatAction.gpu 'gpu' "LiveKernelEvent $(($liveGpu | Select-Object -First 1).Code)" }

# ---------------------------------------------------------------- single event list (newest first)
$Cats = [ordered]@{
  crash    = @((L 'Unexpected shutdowns' 'Spegnimenti imprevisti'), '#c62828')
  bsod     = @((L 'Blue screens' 'Schermate blu'), '#ad1457')
  whea     = @((L 'Hardware errors (WHEA)' 'Errori hardware (WHEA)'), '#6a1b9a')
  disk     = @((L 'Disk / controller' 'Disco / controller'), '#d84315')
  ntfs     = @((L 'NTFS corruption' 'Danneggiamento NTFS'), '#ef6c00')
  thermal  = @((L 'Heat / throttling' 'Calore / rallentamenti'), '#b71c1c')
  gpu      = @((L 'Graphics' 'Grafica'), '#2e7d32')
  wer      = @((L 'Kernel hangs (WER)' 'Blocchi del kernel (WER)'), '#4527a0')
  memory   = @((L 'Memory exhausted' 'Memoria esaurita'), '#00838f')
  dumpfail = @((L 'Dump failures' 'Dump non salvati'), '#546e7a')
  app      = @((L 'App crashes' 'Crash delle app'), '#1565c0')
  other    = @((L 'Other system errors' 'Altri errori di sistema'), '#607d8b')
  planned  = @((L 'Planned restarts' 'Riavvii pianificati'), '#78909c')
}
$Ev = New-Object System.Collections.ArrayList
function Add-Ev($when, $cat, $sev, $title, $detail, $query) { [void]$Ev.Add([pscustomobject]@{ When = $when; Cat = $cat; Sev = $sev; Title = $title; Detail = $detail; Query = $query }) }
$nextStart = L 'Logged at the next startup.' 'Registrato al riavvio successivo.'
foreach ($r in $Kp41Rows) {
  switch ($r.Type) {
    'BSOD'   { Add-Ev $r.Reboot 'crash' 'high' "$(L 'Unexpected shutdown caused by a blue screen' 'Spegnimento imprevisto causato da una schermata blu') $($r.Code)" "$nextStart $($r.Shutdown)" "Kernel-Power 41 bugcheck $($r.Code)" }
    'BUTTON' { Add-Ev $r.Reboot 'crash' 'med' (L 'Forced shutdown: power button held down' 'Spegnimento forzato: tasto di accensione tenuto premuto') "$nextStart $(L 'The PC was probably frozen.' 'Probabilmente il PC era bloccato.') $($r.Shutdown)" 'Kernel-Power 41 PowerButtonTimestamp PC freezes' }
    'SLEEP'  { Add-Ev $r.Reboot 'crash' 'med' (L 'Crash during sleep / hibernation' 'Crash durante sospensione / ibernazione') "$nextStart $($r.Shutdown)" 'Kernel-Power 41 SleepInProgress crash' }
    default  { Add-Ev $r.Reboot 'crash' 'high' (L 'SUDDEN power-off without a blue screen' 'Spegnimento IMPROVVISO senza schermata blu') "$nextStart $(L 'Typical of power supply / overheating.' 'Tipico di alimentazione / surriscaldamento.') $($r.Shutdown)" 'Kernel-Power 41 BugcheckCode 0 PC turns off suddenly' }
  }
}
foreach ($b in $BsodRows) { Add-Ev $b.When 'bsod' 'high' "$($b.Code) $($b.Name)" "$($b.Explanation) $(L 'Parameters' 'Parametri'): $($b.Parameters). $(if ($b.Dump) { "Dump: $($b.Dump)" })" $b.Query }
foreach ($ep in $ThermalEpisodes) {
  $isHot = $ep.Thermal -or $ep.Other
  Add-Ev $ep.Start 'thermal' $(if ($isHot) { 'high' } else { 'low' }) $(if ($isHot) { L 'CPU thermal throttling' 'Rallentamento termico della CPU' } else { (L 'CPU speed limited by the firmware ({0} s, {1} threads)' 'Velocità della CPU limitata dal firmware ({0} s, {1} thread)') -f $ep.Duration, $ep.Threads }) $ep.Example 'Kernel-Processor-Power event 37 speed limited by system firmware'
}
foreach ($s in $EvStats) {
  if ($s.Key -eq 'thermal') { continue }   # already added as episodes
  $sev = if ($s.Key -in 'whea', 'disk') { 'high' } elseif ($s.Key -in 'ntfs', 'gpu', 'memory') { 'med' } else { 'low' }
  foreach ($e in $s.Events) { Add-Ev $e.TimeCreated $s.Key $(if (($s.Key -eq 'whea' -and $e.Level -eq 3) -or ($s.Key -eq 'disk' -and $e.Id -notin 7, 11, 51, 52)) { 'med' } else { $sev }) "$($e.ProviderName) - $(L 'event' 'evento') $($e.Id)" (Msg1 $e) "$($e.ProviderName) event ID $($e.Id)" }
}
foreach ($l in $Live) {
  $c = if ($l.Code -match '^(141|117|1a8|1b8|113|116)$') { 'gpu' } else { 'wer' }
  Add-Ev $l.When $c 'med' "$($l.Event) $($l.Code)" (Msg1 $l.Raw) "$($l.Event) $($l.Code)"
}
foreach ($e in $appErr) {
  $app = "$($e.Properties[0].Value)"; $mod = "$($e.Properties[3].Value)"; $exc = "$($e.Properties[6].Value)"
  Add-Ev $e.TimeCreated 'app' 'low' ((L '{0} crashed (module {1})' '{0} si è chiuso per errore (modulo {1})') -f $app, $mod) (Msg1 $e) "$app crash $mod $exc"
}
$otherList = @($sysErr | Where-Object { $_.Level -le 2 -and -not $matched[$_.RecordId] -and -not ($_.Id -in 41, 6008 -and $_.ProviderName -match 'Kernel-Power|EventLog') } | Select-Object -First 400)
foreach ($e in $otherList) { Add-Ev $e.TimeCreated 'other' 'low' "$($e.ProviderName) - $(L 'event' 'evento') $($e.Id)" (Msg1 $e) "$($e.ProviderName) event ID $($e.Id)" }
foreach ($p in $Plan) { Add-Ev $p.When 'planned' 'low' "$(L 'Planned' 'Pianificato'): $($p.Type) - $($p.Process)" "$($p.Reason) ($(L 'user' 'utente'): $($p.User))" "event 1074 $($p.Exe)" }
$Ev = @($Ev | Sort-Object When -Descending)
$CatCount = @{}; foreach ($k in $Cats.Keys) { $CatCount[$k] = @($Ev | Where-Object Cat -eq $k).Count }

# Most frequent system errors
$TopSys = @($sysErr | Where-Object { $_.Level -le 2 } | Group-Object ProviderName, Id | Sort-Object Count -Descending | Select-Object -First 15 | ForEach-Object {
  $o = [ordered]@{}; $o[(L 'Count' 'Quanti')] = $_.Count; $o[(L 'Source' 'Origine')] = $_.Group[0].ProviderName; $o['ID'] = $_.Group[0].Id
  $o[(L 'Latest' 'Ultimo')] = $_.Group[0].TimeCreated; $o[(L 'Message' 'Messaggio')] = (Msg1 $_.Group[0]); $o['Search'] = "$($_.Group[0].ProviderName) event ID $($_.Group[0].Id)"
  [pscustomobject]$o })

# Raw data export
try {
  $sysErr + $sysLife | Sort-Object TimeCreated -Descending | Select-Object TimeCreated, Id, ProviderName, LevelDisplayName, @{ n = 'Message'; e = { Msg1 $_ } } |
    Export-Csv (Join-Path $RawDir 'system-events.csv') -NoTypeInformation -Encoding UTF8
  $appWer + $appErr | Sort-Object TimeCreated -Descending | Select-Object TimeCreated, Id, ProviderName, @{ n = 'Message'; e = { Msg1 $_ } } |
    Export-Csv (Join-Path $RawDir 'application-events.csv') -NoTypeInformation -Encoding UTF8
  wevtutil epl System (Join-Path $RawDir 'System.evtx') "/q:*[System[TimeCreated[timediff(@SystemTime) <= $([int64]$Days * 86400000)]]]" 2>$null
} catch { Warn "$(L 'Event export' 'Esportazione eventi'): $_" }

# ---------------------------------------------------------------- 6. dumps
Step (L 'Looking for blue screen dump files' 'Ricerca dei file di dump delle schermate blu')
function Read-DumpHeader($path) {
  try {
    $fs = [IO.File]::Open($path, 'Open', 'Read', 'ReadWrite'); $b = New-Object byte[] 0x60; $n = $fs.Read($b, 0, 0x60); $fs.Close()
    if ($n -lt 0x60) { return $null }
    if ([Text.Encoding]::ASCII.GetString($b, 0, 8) -ne 'PAGEDU64') { return $null }
    [pscustomobject]@{ Code = [BitConverter]::ToUInt32($b, 0x38); P1 = [BitConverter]::ToUInt64($b, 0x40); P2 = [BitConverter]::ToUInt64($b, 0x48); P3 = [BitConverter]::ToUInt64($b, 0x50); P4 = [BitConverter]::ToUInt64($b, 0x58) }
  } catch { $null }
}
$Dumps = @()
if (Test-Path $mdDir) { $Dumps += @(Get-ChildItem $mdDir -Filter *.dmp -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending) }
$memInfo = if (Test-Path $memDmp) { Get-Item $memDmp } else { $null }
$DumpDir = Join-Path $OutDir 'minidump'
$DumpRows = foreach ($f in $Dumps) {
  $h = Read-DumpHeader $f.FullName
  $d = if ($h) { Describe-Bug $h.Code $h.P1 } else { @((L '(empty or unreadable)' '(vuoto o illeggibile)'), '', '') }
  if ($Dumps.IndexOf($f) -lt 20) { New-Item -ItemType Directory -Force $DumpDir | Out-Null; Copy-Item $f.FullName $DumpDir -ErrorAction SilentlyContinue }
  $o = [ordered]@{}; $o[(L 'Date' 'Data')] = $f.LastWriteTime; $o['File'] = $f.Name; $o['KB'] = [math]::Round($f.Length / 1KB)
  $o[(L 'Code' 'Codice')] = $(if ($h) { '0x{0:X}' -f $h.Code }); $o[(L 'Name' 'Nome')] = $d[0]
  $o[(L 'Parameters' 'Parametri')] = $(if ($h) { '0x{0:X}, 0x{1:X}, 0x{2:X}, 0x{3:X}' -f $h.P1, $h.P2, $h.P3, $h.P4 }); $o['Search'] = $(if ($h) { Bug-Query $h.Code $h.P1 })
  [pscustomobject]$o
}
$DumpRows = @($DumpRows)
Info ((L 'Minidumps found: {0}{1}' 'Minidump trovati: {0}{1}') -f $DumpRows.Count, $(if ($memInfo) { "; MEMORY.DMP: $([math]::Round($memInfo.Length / 1MB)) MB $(L 'dated' 'del') $($memInfo.LastWriteTime.ToString($DF))" } else { '' }))
$emptyDumps = @($Dumps | Where-Object { $_.Length -eq 0 })
if ($emptyDumps.Count) { Add-Finding 'INFO' ((L '{0} empty dump file(s)' '{0} file di dump vuoti') -f $emptyDumps.Count) (L 'Windows started writing the dump but the PC turned off before it finished: a very abrupt power-off.' 'Windows ha iniziato a scrivere il dump ma il PC si è spento prima di finire: uno spegnimento molto brusco.') (L 'Points towards a power/hardware cause.' "Fa pensare a una causa di alimentazione o hardware.") 'sec-dumps' 'minidump 0 bytes empty crash dump' }

# ---------------------------------------------------------------- 7. drivers
Step (L 'Third-party drivers loaded in the kernel' 'Driver di terze parti caricati nel kernel')
$DrvRows = @()
try {
  foreach ($sd in Get-CimInstance Win32_SystemDriver | Where-Object { $_.State -eq 'Running' }) {
    $p = "$($sd.PathName)" -replace '^\\\?\?\\', '' -replace '^\\SystemRoot\\', "$env:windir\" -replace '^System32\\', "$env:windir\System32\" -replace '^"|"$', ''
    if (-not (Test-Path -LiteralPath $p)) { continue }
    $vi = (Get-Item -LiteralPath $p).VersionInfo
    if ("$($vi.CompanyName)" -match '^Microsoft') { continue }
    $o = [ordered]@{}; $o['Driver'] = $sd.Name; $o[(L 'Description' 'Descrizione')] = $sd.DisplayName; $o[(L 'Vendor' 'Produttore')] = $vi.CompanyName
    $o[(L 'Version' 'Versione')] = $vi.FileVersion; $o[(L 'Date' 'Data')] = (Get-Item -LiteralPath $p).LastWriteTime.ToString('yyyy-MM-dd'); $o['File'] = $p; $o['Search'] = "$([IO.Path]::GetFileName($p)) driver BSOD"
    $DrvRows += [pscustomobject]$o
  }
} catch { Warn "Driver: $_" }
$DrvRows = @($DrvRows | Sort-Object { $_.((L 'Vendor' 'Produttore')) }, Driver)
Info ((L 'Running non-Microsoft drivers: {0}' 'Driver non Microsoft in esecuzione: {0}') -f $DrvRows.Count)
$drvText = { "$($_.Driver) $($_.((L 'Vendor' 'Produttore'))) $($_.((L 'Description' 'Descrizione')))" }
$risky = @($DrvRows | Where-Object { (& $drvText) -match 'avast|avg|kaspersky|mcafee|norton|symantec|bitdefender|eset|sophos|malwarebytes|vanguard|vgk|easyanticheat|battleye|faceit|rtcore|msio|asio|gdrv|winring|inpout|winio|physmem|cpuz|hwinfo|aida|razer|corsair|icue|armoury|aura|lghub|nzxt|throttlestop|xtu|ryzen master|amdryzenmaster|riot|openrgb|signalrgb|lian' })
if ($risky.Count) { Add-Finding 'INFO' (L 'Antivirus/anti-cheat/overclocking/RGB drivers present' 'Presenti driver di antivirus, anti-cheat, overclock o RGB') (($risky | ForEach-Object { "$($_.Driver) ($($_.((L 'Vendor' 'Produttore'))))" }) -join ', ') (L 'These drivers are frequently involved in blue screens: if the BSODs are of the "Driver" type, try temporarily uninstalling these programs.' 'Questi driver sono spesso coinvolti nelle schermate blu: se le BSOD sono di tipo "Driver", prova a disinstallare temporaneamente questi programmi.') 'sec-drivers' "$(($risky | Select-Object -First 1).Driver) driver BSOD" }

# Several RGB programs at once: they compete for the RAM SMBus and the USB controllers
$rgbFamilies = [ordered]@{ 'Corsair iCUE' = 'corsair|icue|CorsairLLAccess'; 'OpenRGB' = 'openrgb'; 'SignalRGB' = 'signalrgb|signal rgb'; 'ASUS Armoury/Aura' = 'armoury|aura|lightingservice|asus.*light'; 'MSI Center/Mystic Light' = 'mystic|msi.*center|msi.*light'; 'GIGABYTE RGB Fusion/GCC' = 'rgb fusion|gigabyte control|\bgcc\b|gdrv'; 'NZXT CAM' = 'nzxt'; 'Lian Li L-Connect' = 'l-connect|lianli|lian li'; 'Razer Synapse/Chroma' = 'razer|chroma'; 'Logitech G Hub' = 'lghub|g hub' }
$svcText = (@(Get-CimInstance Win32_Service -ErrorAction SilentlyContinue | Where-Object { $_.State -eq 'Running' } | ForEach-Object { "$($_.Name) $($_.DisplayName) $($_.PathName)" }) + @($DrvRows | ForEach-Object { & $drvText })) -join "`n"
$rgbFound = @($rgbFamilies.Keys | Where-Object { $svcText -match $rgbFamilies[$_] })
if ($rgbFound.Count -ge 2) { Add-Finding 'INFO' ((L '{0} RGB/lighting programs running together' '{0} programmi RGB/illuminazione attivi insieme') -f $rgbFound.Count) ($rgbFound -join ', ') (L 'Several lighting programs accessing the same RAM (SMBus) and USB controllers can conflict: stuck lights, stutters, freezes. Keep a single one in control of each device.' 'Più programmi di illuminazione che accedono alla stessa RAM (SMBus) e agli stessi controller USB possono andare in conflitto: luci bloccate, scatti, blocchi. Tieni un solo programma a controllare ciascun dispositivo.') 'sec-drivers' "$($rgbFound[0]) $($rgbFound[1]) conflict SMBus" }

$ProbDevRows = @()
try {
  Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DriverProviderName -and $_.DriverProviderName -notmatch '^Microsoft' } |
    Select-Object DeviceName, DriverProviderName, DriverVersion, DriverDate, DeviceClass | Sort-Object DeviceClass |
    Export-Csv (Join-Path $RawDir 'device-drivers.csv') -NoTypeInformation -Encoding UTF8
  $ProbDevRows = @(Get-CimInstance Win32_PnPEntity | Where-Object { $_.ConfigManagerErrorCode -and $_.ConfigManagerErrorCode -ne 0 } | ForEach-Object {
    $o = [ordered]@{}; $o[(L 'Device' 'Dispositivo')] = $_.Name; $o[(L 'Error code' 'Codice di errore')] = $_.ConfigManagerErrorCode; $o['Hardware ID'] = (@($_.HardwareID) | Select-Object -First 1); $o['Search'] = "Device Manager code $($_.ConfigManagerErrorCode) $($_.Name)"
    [pscustomobject]$o })
  if ($ProbDevRows.Count) { Add-Finding 'INFO' ((L '{0} device(s) with problems in Device Manager' '{0} dispositivi con problemi in Gestione dispositivi') -f $ProbDevRows.Count) (($ProbDevRows | ForEach-Object { "$($_.((L 'Device' 'Dispositivo'))) ($(L 'code' 'codice') $($_.((L 'Error code' 'Codice di errore'))))" }) -join '; ') (L 'Install the correct driver for these devices.' 'Installa il driver corretto per questi dispositivi.') 'sec-drivers' "Device Manager error code $(($ProbDevRows | Select-Object -First 1).((L 'Error code' 'Codice di errore')))" }
} catch {}
try { Get-HotFix | Sort-Object InstalledOn -Descending | Select-Object -First 15 HotFixID, Description, InstalledOn | Export-Csv (Join-Path $RawDir 'updates.csv') -NoTypeInformation -Encoding UTF8 } catch {}

# ---------------------------------------------------------------- 8. full analysis
$Tests = [ordered]@{}
$Analyses = @()
if ($Full) {
  # ---- WinDbg
  Step (L 'Analyzing dumps with WinDbg' 'Analisi dei dump con WinDbg')
  function Find-Cdb {
    $arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'amd64' }
    $c = @("${env:ProgramFiles(x86)}\Windows Kits\10\Debuggers\x64\cdb.exe", "$env:ProgramFiles\Windows Kits\10\Debuggers\x64\cdb.exe")
    foreach ($pk in @(Get-AppxPackage -Name Microsoft.WinDbg -ErrorAction SilentlyContinue) + @(Get-AppxPackage -AllUsers -Name Microsoft.WinDbg -ErrorAction SilentlyContinue)) { if ($pk) { $c += Join-Path $pk.InstallLocation "$arch\cdb.exe" } }
    $c | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
  }
  $toAnalyze = @($Dumps | Where-Object { $_.Length -gt 0 } | Select-Object -First 5)
  if (-not $toAnalyze.Count -and $memInfo -and $memInfo.Length -gt 0) { $toAnalyze = @($memInfo) }
  if (-not $toAnalyze.Count) { Info (L 'No dumps to analyze.' 'Nessun dump da analizzare.') }
  else {
    $cdb = Find-Cdb
    # winget from its protected package folder, not from the user's one
    $winget = @(Get-AppxPackage -Name Microsoft.DesktopAppInstaller -ErrorAction SilentlyContinue | ForEach-Object { Join-Path $_.InstallLocation 'winget.exe' } | Where-Object { Test-Path -LiteralPath $_ }) | Select-Object -First 1
    if (-not $cdb -and $winget) {
      $doInstall = switch ($WinDbg) {
        'install' { $true }
        'ask' { (Read-Host (L '    WinDbg (free Microsoft debugger) is not installed. Install it now to analyze the dumps? [Y/n]' '    WinDbg (debugger gratuito di Microsoft) non è installato. Installarlo ora per analizzare i dump? [S/n]')) -notmatch '^[nN]' }
        default { $false }
      }
      if ($doInstall) {
        Info (L 'Installing WinDbg with winget...' 'Installazione di WinDbg con winget...')
        & $winget install --id Microsoft.WinDbg -e --silent --accept-package-agreements --accept-source-agreements | Out-Null
        $cdb = Find-Cdb
      }
    }
    if (-not $cdb) { Warn (L 'WinDbg not available: detailed dump analysis skipped (the dumps are still included in the report).' "WinDbg non disponibile: analisi dettagliata dei dump saltata (i dump sono comunque inclusi nel report).") }
    else {
      Info "Debugger: $cdb"
      $symDir = if ($AsAdmin) { Join-Path $WorkBase 'symbols' } else { Join-Path $env:SystemDrive 'symbols' }
      $symPath = "srv*$symDir*https://msdl.microsoft.com/download/symbols"
      if ($WorkDir) {
        # The debugger also loads extensions from the user's profile, where any program can put one
        $env:LOCALAPPDATA = $env:TEMP; $env:APPDATA = $env:TEMP; $env:USERPROFILE = $env:TEMP
        Get-ChildItem env: | Where-Object { $_.Name -match '^(_NT_|DBG)' } | ForEach-Object { Remove-Item -LiteralPath "env:$($_.Name)" }
      }
      foreach ($f in $toAnalyze) {
        $log = Join-Path $OutDir ("windbg-analysis-{0}.txt" -f [IO.Path]::GetFileNameWithoutExtension($f.Name))
        Info ((L 'Analyzing {0} (may take a few minutes: downloading symbols)...' 'Analisi di {0} (può richiedere qualche minuto: download dei simboli)...') -f $f.Name)
        Set-Status 'running' ((L 'WinDbg: analyzing {0}' 'WinDbg: analisi di {0}') -f $f.Name)
        try {
          $pr = Start-Process -FilePath $cdb -ArgumentList @('-z', "`"$($f.FullName)`"", '-y', "`"$symPath`"", '-c', '"!analyze -v; q"') -RedirectStandardOutput $log -WorkingDirectory $OutDir -NoNewWindow -PassThru
          if (-not $pr.WaitForExit(600000)) { $pr.Kill(); Warn (L 'Timeout (10 minutes), analysis aborted.' 'Tempo scaduto (10 minuti), analisi interrotta.') }
          $txt = Get-Content $log -Raw -ErrorAction SilentlyContinue
          function Grab($k) { if ($txt -match "(?m)^$k\s*:\s*(.+)$") { $matches[1].Trim() } else { '' } }
          $a = [pscustomobject]@{ Date = $f.LastWriteTime; Dump = $f.Name; Code = (Grab 'BUGCHECK_CODE'); Module = (Grab 'MODULE_NAME'); Image = (Grab 'IMAGE_NAME'); Process = (Grab 'PROCESS_NAME'); Bucket = (Grab 'FAILURE_BUCKET_ID'); Search = '' }
          $a.Search = $(if ($a.Bucket) { $a.Bucket } else { "BSOD $($a.Code) $($a.Image)" })
          $Analyses += $a
          Info ("  -> code {0}, module {1}, process {2}, bucket {3}" -f $a.Code, $a.Module, $a.Process, $a.Bucket)
        } catch { Warn "WinDbg: $_" }
      }
      $generic = '^(nt|ntkrnlmp|ntoskrnl|hardware|memory_corruption|hal|Unknown_Module.*|)$'
      $suspects = @($Analyses | Where-Object { $_.Module -notmatch $generic -and $_.Image -notmatch '^(ntkrnlmp\.exe|ntoskrnl\.exe|memory_corruption|hardware|Unknown_Image)$' } | Group-Object Image)
      foreach ($g in $suspects) {
        $own = ($DrvRows | Where-Object { $_.File -match [regex]::Escape($g.Name) } | Select-Object -First 1)
        Add-Finding 'HIGH' "$(L 'WinDbg points to the driver' 'WinDbg indica il driver'): $($g.Name)" "$((L 'Found in {0} analyzed dump(s)' 'Trovato in {0} dump analizzati') -f $g.Count)$(if ($own) { " ($(L 'vendor' 'produttore'): $($own.((L 'Vendor' 'Produttore'))), $(L 'description' 'descrizione'): $($own.((L 'Description' 'Descrizione'))))" }). Bucket: $(($g.Group | Select-Object -First 1).Bucket)" (L 'Update or uninstall the software/driver named here (search the file name online to find out what it belongs to).' 'Aggiorna o disinstalla il programma/driver indicato (cerca online il nome del file per capire a cosa appartiene).') 'sec-dumps' "$($g.Name) BSOD $(($g.Group | Select-Object -First 1).Bucket)"
      }
      $memA = @($Analyses | Where-Object { $_.Module -match 'hardware|memory_corruption' -or $_.Bucket -match 'MEMORY_CORRUPTION|HARDWARE|PAGE_HASH|WHEA' })
      if ($memA.Count) {
        Add-Finding 'HIGH' (L 'WinDbg points to memory/hardware corruption' 'WinDbg indica un danneggiamento di memoria o hardware') ((($Analyses | ForEach-Object { $_.Bucket }) | Select-Object -Unique) -join '; ') "$($CatAction.ram) $($CatAction.disk)" 'sec-dumps' $memA[0].Bucket
      }
    }
  }

  # ---- chkdsk
  Step ((L 'Checking the {0} file system (read-only chkdsk)' 'Controllo del file system di {0} (chkdsk in sola lettura)') -f $env:SystemDrive)
  $out = Clean-Lines (& "$SysDir\cmd.exe" /c "$SysDir\chkdsk.exe $env:SystemDrive 2>&1")
  $rc = $LASTEXITCODE
  $out | Out-File (Join-Path $RawDir 'chkdsk.txt') -Encoding UTF8
  $Tests[(L 'chkdsk (read-only)' 'chkdsk (sola lettura)')] = $(if ($rc -eq 0) { L 'OK - no errors' 'OK - nessun errore' } else { (L 'ERRORS FOUND (exit code {0}) - see data\chkdsk.txt' 'ERRORI TROVATI (codice {0}) - vedi data\chkdsk.txt') -f $rc })
  if ($rc -ne 0) { Add-Finding 'MEDIUM' (L 'chkdsk found file system errors' 'chkdsk ha trovato errori nel file system') "$(L 'Exit code' 'Codice di uscita') $rc." (L 'From an administrator prompt run "chkdsk C: /f" and restart.' 'Da un prompt come amministratore esegui "chkdsk C: /f" e riavvia.') 'sec-tests' 'chkdsk errors found cannot continue in read-only mode' }

  # ---- sfc / dism
  Step (L 'Verifying system files (DISM and SFC, a few minutes)' 'Verifica dei file di sistema (DISM e SFC, qualche minuto)')
  $dism = (Clean-Lines (DISM /Online /Cleanup-Image /CheckHealth)) -join "`r`n"; $dRc = $LASTEXITCODE
  $sfc = (Clean-Lines (sfc /verifyonly)) -join "`r`n"; $sRc = $LASTEXITCODE
  "DISM CheckHealth (exit $dRc)`r`n$dism`r`n`r`nSFC /verifyonly (exit $sRc)`r`n$sfc" | Out-File (Join-Path $RawDir 'dism-sfc.txt') -Encoding UTF8
  $Tests['DISM CheckHealth'] = $(if ($dRc -eq 0) { 'OK' } else { (L 'exit code {0} - see data\dism-sfc.txt' 'codice {0} - vedi data\dism-sfc.txt') -f $dRc })
  $Tests['SFC verifyonly'] = $(if ($sRc -eq 0) { L 'OK - no integrity violations' 'OK - nessuna violazione di integrità' } else { (L 'VIOLATIONS FOUND (exit code {0}) - see data\dism-sfc.txt' 'VIOLAZIONI TROVATE (codice {0}) - vedi data\dism-sfc.txt') -f $sRc })
  if ($sRc -ne 0) { Add-Finding 'MEDIUM' (L 'Damaged system files' 'File di sistema danneggiati') (L 'SFC found Windows files that failed the integrity check.' "SFC ha trovato file di Windows che non superano il controllo di integrità.") $CatAction.system 'sec-tests' 'sfc found integrity violations fix DISM RestoreHealth' }

  # ---- RAM and disk tests
  Add-Type -TypeDefinition @'
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
public static class CrashTests {
  static ulong Mix(ulong s, long c, long i) { ulong x = s ^ ((ulong)c << 32) ^ (ulong)i; x ^= x >> 33; x *= 0xff51afd7ed558ccdUL; x ^= x >> 33; x *= 0xc4ceb9fe1a85ec53UL; x ^= x >> 33; return x; }
  public static long[] RamTest(int totalMB, int passes) {
    const int chunkMB = 64; int per = chunkMB * 1024 * 1024 / 8; int n = totalMB / chunkMB;
    ulong[][] ch = new ulong[n][];
    for (int c = 0; c < n; c++) { try { ch[c] = new ulong[per]; } catch (OutOfMemoryException) { n = c; break; } }
    long bad = 0; var sw = Stopwatch.StartNew();
    for (int p = 0; p < passes; p++) {
      ulong seed = 0x9E3779B97F4A7C15UL * (ulong)(p + 1);
      for (int inv = 0; inv < 2; inv++) {
        ulong m = inv == 0 ? 0UL : ulong.MaxValue;
        for (int c = 0; c < n; c++) { ulong[] a = ch[c]; for (int i = 0; i < per; i++) a[i] = Mix(seed, c, i) ^ m; }
        for (int c = 0; c < n; c++) { ulong[] a = ch[c]; for (int i = 0; i < per; i++) if (a[i] != (Mix(seed, c, i) ^ m)) bad++; }
      }
      Console.WriteLine("    pass {0}/{1}: errors = {2}", p + 1, passes, bad);
    }
    ch = null; GC.Collect();
    return new long[] { (long)n * chunkMB, passes, bad, (long)sw.Elapsed.TotalSeconds };
  }
  [DllImport("kernel32.dll", SetLastError = true, CharSet = CharSet.Unicode)] static extern IntPtr CreateFileW(string n, uint a, uint s, IntPtr sa, uint d, uint f, IntPtr t);
  [DllImport("kernel32.dll", SetLastError = true)] static extern bool WriteFile(IntPtr h, IntPtr b, uint n, out uint w, IntPtr o);
  [DllImport("kernel32.dll", SetLastError = true)] static extern bool ReadFile(IntPtr h, IntPtr b, uint n, out uint r, IntPtr o);
  [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
  [DllImport("kernel32.dll")] static extern IntPtr VirtualAlloc(IntPtr a, UIntPtr s, uint t, uint p);
  [DllImport("kernel32.dll")] static extern bool VirtualFree(IntPtr a, UIntPtr s, uint t);
  // Returns: [MB, passes, corrupted blocks, write MB/s, read MB/s, Win32 error code (0 = ok), failed phase (0 none, 1 create, 2 write, 3 read)]
  public static long[] DiskTest(string path, int totalMB, int passes) {
    const int chunk = 4 * 1024 * 1024; int nChunks = totalMB / 4; int per = chunk / 8;
    IntPtr buf = VirtualAlloc(IntPtr.Zero, (UIntPtr)chunk, 0x3000, 0x04);
    long[] arr = new long[per]; long[] rd = new long[per]; long bad = 0; double ws = 0, rs = 0;
    try {
      for (int p = 0; p < passes; p++) {
        ulong seed = 0xA5A5A5A5DEADBEEFUL + (ulong)p * 7919UL;
        IntPtr h = CreateFileW(path, 0xC0000000, 0, IntPtr.Zero, 2, 0xA0000000, IntPtr.Zero);
        if (h == new IntPtr(-1)) return new long[] { totalMB, passes, bad, 0, 0, Marshal.GetLastWin32Error(), 1 };
        var sw = Stopwatch.StartNew();
        for (int c = 0; c < nChunks; c++) {
          for (int i = 0; i < per; i++) arr[i] = (long)Mix(seed, c, i);
          Marshal.Copy(arr, 0, buf, per); uint w;
          if (!WriteFile(h, buf, (uint)chunk, out w, IntPtr.Zero) || w != chunk) { int e = Marshal.GetLastWin32Error(); CloseHandle(h); return new long[] { totalMB, passes, bad, 0, 0, e, 2 }; }
        }
        CloseHandle(h); ws = totalMB / sw.Elapsed.TotalSeconds;
        h = CreateFileW(path, 0x80000000, 0, IntPtr.Zero, 3, 0x20000000, IntPtr.Zero);
        sw.Restart(); long badChunks = 0;
        for (int c = 0; c < nChunks; c++) {
          uint r; if (!ReadFile(h, buf, (uint)chunk, out r, IntPtr.Zero) || r != chunk) { int e = Marshal.GetLastWin32Error(); CloseHandle(h); return new long[] { totalMB, passes, bad, (long)ws, 0, e, 3 }; }
          Marshal.Copy(buf, rd, 0, per);
          for (int i = 0; i < per; i++) if (rd[i] != (long)Mix(seed, c, i)) { badChunks++; break; }
        }
        CloseHandle(h); rs = totalMB / sw.Elapsed.TotalSeconds; bad += badChunks;
        Console.WriteLine("    pass {0}/{1}: corrupted blocks = {2} (write {3:N0} MB/s, read {4:N0} MB/s)", p + 1, passes, badChunks, ws, rs);
      }
    } finally { VirtualFree(buf, UIntPtr.Zero, 0x8000); }
    return new long[] { totalMB, passes, bad, (long)ws, (long)rs, 0, 0 };
  }
}
'@ -ErrorAction SilentlyContinue

  Step (L 'RAM test (inside Windows, basic check)' 'Test della RAM (dentro Windows, controllo di base)')
  $freeMB = [int]($os.FreePhysicalMemory / 1024)
  $testMB = [math]::Max(256, [math]::Min(8192, [int]($freeMB * 0.5)))
  Info ((L 'Using {0} MB of free RAM...' 'Uso {0} MB di RAM libera...') -f $testMB)
  try {
    $r = [CrashTests]::RamTest($testMB, 3)
    $Tests[(L 'RAM test' 'Test della RAM')] = (L '{0} MB tested, {1} passes (pattern + inverse), {2} errors, {3:N0} s' '{0} MB testati, {1} passaggi (schema + inverso), {2} errori, {3:N0} s') -f $r[0], $r[1], $r[2], $r[3]
    Info $Tests[(L 'RAM test' 'Test della RAM')]
    if ($r[2] -gt 0) { Add-Finding 'HIGH' (L 'The RAM test found ERRORS' 'Il test della RAM ha trovato ERRORI') $Tests[(L 'RAM test' 'Test della RAM')] $CatAction.ram 'sec-tests' 'RAM errors MemTest86 faulty RAM' }
  } catch { $Tests[(L 'RAM test' 'Test della RAM')] = "$(L 'not run' 'non eseguito'): $_" }

  Step ((L 'Disk write/read-back test on {0}' 'Test di scrittura e rilettura del disco {0}') -f $env:SystemDrive)
  $tf = Join-Path $(if ($WorkDir) { $WorkDir } else { $env:SystemDrive }) 'crashtest-tmp.bin'
  $freeGB = (Get-Volume -DriveLetter $env:SystemDrive[0] -ErrorAction SilentlyContinue).SizeRemaining / 1GB
  if ($freeGB -gt 20) {
    try {
      $r = [CrashTests]::DiskTest($tf, 2048, 2)
      if ($r[5]) { $Tests[(L 'Disk test' 'Test del disco')] = (L 'error {0} during {1}' 'errore {0} durante {1}') -f $r[5], @{ 1 = (L 'file creation' 'la creazione del file'); 2 = (L 'write' 'la scrittura'); 3 = (L 'read' 'la lettura') }[[int]$r[6]] }
      else { $Tests[(L 'Disk test' 'Test del disco')] = (L '{0} MB x {1} passes (direct unbuffered I/O), {2} corrupted 4 MB blocks; write ~{3:N0} MB/s, read ~{4:N0} MB/s' '{0} MB x {1} passaggi (I/O diretto senza cache), {2} blocchi da 4 MB corrotti; scrittura ~{3:N0} MB/s, lettura ~{4:N0} MB/s') -f $r[0], $r[1], $r[2], $r[3], $r[4] }
      Info $Tests[(L 'Disk test' 'Test del disco')]
      if ($r[2] -gt 0 -or $r[5]) { Add-Finding 'HIGH' (L 'The disk test found corrupted data or errors' 'Il test del disco ha trovato dati corrotti o errori') $Tests[(L 'Disk test' 'Test del disco')] $CatAction.disk 'sec-tests' 'SSD silent data corruption' }
    } catch { $Tests[(L 'Disk test' 'Test del disco')] = "$(L 'not run' 'non eseguito'): $_" } finally { Remove-Item $tf -Force -ErrorAction SilentlyContinue }
  } else { $Tests[(L 'Disk test' 'Test del disco')] = L 'skipped: less than 20 GB free' 'saltato: meno di 20 GB liberi' }
  $Tests[(L 'Note' 'Nota')] = L 'A short test that passes does not rule out an intermittent fault. For RAM the most reliable test is MemTest86 from a USB stick.' 'Un test breve superato non esclude un guasto intermittente. Per la RAM il test più affidabile è MemTest86 da chiavetta USB.'
}

# ---------------------------------------------------------------- 9. verdict
Step (L 'Generating the report' 'Creazione del report')
if (-not $Kp41Rows.Count -and -not $BsodRows.Count -and -not $EventReadErrors['System']) {
  Add-Finding 'INFO' ((L 'No unexpected shutdowns logged in the last {0} days' 'Nessuno spegnimento imprevisto registrato negli ultimi {0} giorni') -f $Days) (L 'Windows did not record any crash or sudden shutdown in this period.' 'Windows non ha registrato crash o spegnimenti improvvisi in questo periodo.') (L 'If the problem exists, it may be sleep/hibernation, a monitor turning off (PC still on) or older events: run again with a longer period.' 'Se il problema esiste, può trattarsi di sospensione/ibernazione, di un monitor che si spegne (col PC acceso) o di eventi più vecchi: ripeti con un periodo più lungo.') '' 'PC turns off but no Kernel-Power 41 event'
}
$sevOrder = @{ HIGH = 0; MEDIUM = 1; INFO = 2 }
$Findings = @($Findings | Sort-Object { $sevOrder[$_.Sev] })

$pcieWhea = @($WheaRows | Where-Object { $_.((L 'Source' 'Origine')) -eq 'PCI Express' })
$Main = if ($nHard -gt $nBsod -and $nHard -ge 1) { L 'The PC turns off instantly WITHOUT a blue screen: the most likely cause is POWER or TEMPERATURE (power supply, overheating, wall socket/power strip, motherboard).' "Il PC si spegne di colpo SENZA schermata blu: la causa più probabile è ALIMENTAZIONE o TEMPERATURA (alimentatore, surriscaldamento, presa/ciabatta, scheda madre)." }
  elseif ($BsodRows.Count -ge 2) { $top = ($BsodRows | Group-Object Category | Sort-Object Count -Descending | Select-Object -First 1).Name; (L 'Recurring blue screens, main category: {0}.' 'Schermate blu ricorrenti, categoria principale: {0}.') -f $CatName[$top] }
  elseif ($pcieWhea.Count -and $CatCount.gpu) { L 'PCIe errors together with graphics driver problems: the graphics card link (seating, power cable, riser, slot, PCIe generation) is the main suspect.' 'Errori PCIe insieme a problemi del driver video: il collegamento della scheda video (inserimento, cavo di alimentazione, riser, slot, generazione PCIe) è il sospettato principale.' }
  elseif ($BsodRows.Count) { (L 'A single blue screen, category: {0}. One isolated BSOD is not necessarily a recurring problem.' 'Una sola schermata blu, categoria: {0}. Una BSOD isolata non indica per forza un problema ricorrente.') -f $CatName[$BsodRows[0].Category] }
  elseif ($nBtn) { L 'PC freezes resolved by holding the power button: likely graphics driver, unstable RAM or overheating.' 'Blocchi del PC risolti tenendo premuto il tasto di accensione: probabili driver video, RAM instabile o surriscaldamento.' }
  elseif ($EventReadErrors['System']) { L 'The System event log could not be read: this report cannot tell whether there were crashes or shutdowns.' 'Il registro eventi Sistema non è stato letto: questo report non può dire se ci sono stati crash o spegnimenti.' }
  elseif ($CatCount.gpu) { L 'No crashes, but graphics driver problems: see the graphics findings.' 'Nessun crash, ma problemi del driver video: vedi i risultati sulla grafica.' }
  else { L 'No obvious cause in the logs: see the findings below.' 'Nessuna causa evidente nei registri: vedi i risultati qui sotto.' }

# ---------------------------------------------------------------- HTML report
$css = @'
:root{--bg:#f4f6f9;--fg:#1d2128;--card:#fff;--mut:#5b6472;--bd:#dde1e7;--hi:#c62828;--md:#e08600;--lo:#90a4ae;--in:#1565c0;--th:#eef1f5;--acc:#1565c0}
@media (prefers-color-scheme:dark){:root{--bg:#121519;--fg:#e6e9ee;--card:#1c2026;--mut:#9aa3b1;--bd:#2f3640;--hi:#ef5350;--md:#ffb74d;--lo:#607d8b;--in:#64b5f6;--th:#232830;--acc:#64b5f6}}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:16px}
body{font:14px/1.5 system-ui,"Segoe UI",sans-serif;background:var(--bg);color:var(--fg);margin:0}
a{color:var(--acc);text-decoration:none}a:hover{text-decoration:underline}
.layout{display:flex;max-width:1400px;margin:auto}
nav.side{position:sticky;top:0;align-self:flex-start;height:100vh;overflow-y:auto;width:250px;flex:none;padding:18px 12px;border-right:1px solid var(--bd)}
nav.side .brand{font-weight:700;font-size:15px;margin:0 8px 14px}
nav.side a{display:flex;justify-content:space-between;align-items:center;padding:5px 10px;border-radius:7px;color:var(--fg);margin:1px 0}
nav.side a:hover{background:var(--th);text-decoration:none}nav.side a.on{background:var(--th);font-weight:600}
nav.side .grp{font-size:11px;text-transform:uppercase;letter-spacing:.06em;color:var(--mut);margin:14px 10px 4px}
nav.side .dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:8px}
.cnt{font-size:12px;color:var(--mut);background:var(--bg);border:1px solid var(--bd);border-radius:10px;padding:0 7px;min-width:26px;text-align:center}
main{flex:1;min-width:0;padding:22px 28px 60px}
h1{margin:0 0 4px;font-size:24px}h2{margin:34px 0 10px;font-size:19px;border-bottom:2px solid var(--bd);padding-bottom:5px}h3{font-size:15px;margin:18px 0 6px}
.mut{color:var(--mut)}.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:14px 18px;margin:10px 0}
.hyp{font-size:16px;font-weight:600;border-left:6px solid var(--hi)}
.kpi{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));gap:10px;margin-top:12px}
.kpi a{display:block;background:var(--card);border:1px solid var(--bd);border-top:4px solid var(--c,var(--bd));border-radius:10px;padding:10px 14px;color:var(--fg)}
.kpi a:hover{text-decoration:none;border-color:var(--c,var(--acc))}.kpi b{display:block;font-size:26px;line-height:1.2}.kpi span{font-size:12.5px;color:var(--mut)}
.kpi a.zero{opacity:.55}
.f{border-left:6px solid var(--lo)}.f.HIGH{border-left-color:var(--hi)}.f.MEDIUM{border-left-color:var(--md)}
.f p{margin:6px 0}.f .act{display:flex;gap:14px;flex-wrap:wrap;margin-top:8px;font-size:13px}
.tag{display:inline-block;font-size:11px;font-weight:700;padding:1px 8px;border-radius:10px;color:#fff;background:var(--lo);margin-right:8px;vertical-align:1px}
.tag.HIGH{background:var(--hi)}.tag.MEDIUM{background:var(--md)}
.chips{display:flex;flex-wrap:wrap;gap:6px;margin:8px 0}
.chip{border:1px solid var(--bd);background:var(--card);color:var(--fg);border-radius:16px;padding:3px 11px;font-size:12.5px;cursor:pointer;display:inline-flex;align-items:center;gap:6px}
.chip.on{background:var(--fg);color:var(--bg);border-color:var(--fg)}.chip .dot{width:8px;height:8px;border-radius:50%}
.tools{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin:6px 0 4px}
.tools input{flex:1;min-width:200px;padding:7px 11px;border:1px solid var(--bd);border-radius:8px;background:var(--card);color:var(--fg);font:inherit}
.badge{display:inline-block;font-size:11px;font-weight:600;color:#fff;border-radius:9px;padding:1px 8px;white-space:nowrap;cursor:pointer}
table{border-collapse:collapse;width:100%;background:var(--card);font-size:13px;margin:6px 0}
th,td{border-bottom:1px solid var(--bd);padding:6px 9px;text-align:left;vertical-align:top}th{background:var(--th);font-weight:600;position:sticky;top:0}
.wrap{overflow-x:auto;border:1px solid var(--bd);border-radius:10px}
#evt td.t{white-space:nowrap;font-variant-numeric:tabular-nums;color:var(--mut)}
#evt tr.ev.high td:first-child{box-shadow:inset 4px 0 var(--hi)}#evt tr.ev.med td:first-child{box-shadow:inset 4px 0 var(--md)}
#evt tr.day td{background:var(--th);font-weight:600;font-size:12.5px;padding:4px 9px}
#evt .ttl{font-weight:600}#evt details summary{cursor:pointer;color:var(--mut)}#evt details[open] summary{color:var(--fg)}
#evt .det{color:var(--mut);word-break:break-word}
.g{white-space:nowrap;font-size:12.5px}
.empty{padding:16px;color:var(--mut);text-align:center}
@media (max-width:900px){.layout{display:block}nav.side{position:sticky;top:0;z-index:5;height:auto;width:auto;display:flex;overflow-x:auto;white-space:nowrap;border-right:0;border-bottom:1px solid var(--bd);background:var(--bg);padding:8px 10px}
nav.side .brand,nav.side .grp{display:none}nav.side a{flex:none;margin-right:4px}main{padding:16px}}
'@
$jsShown = L ' event(s) shown' ' eventi mostrati'
$js = @'
(function(){
  var rows=[].slice.call(document.querySelectorAll('#evt tbody tr'));
  var cat='all', q='';
  var lbl=document.getElementById('shown');
  function apply(){
    var n=0, lastDay=null, dayHas=false;
    rows.forEach(function(r){
      if(r.classList.contains('day')){ if(lastDay) lastDay.hidden=!dayHas; lastDay=r; dayHas=false; return; }
      var ok=(cat==='all'||r.getAttribute('data-c')===cat)&&(!q||r.textContent.toLowerCase().indexOf(q)>=0);
      r.hidden=!ok; if(ok){n++;dayHas=true;}
    });
    if(lastDay) lastDay.hidden=!dayHas;
    lbl.textContent=n+'__SHOWN__';
    document.getElementById('noev').hidden=n>0;
    [].forEach.call(document.querySelectorAll('.chip'),function(c){c.classList.toggle('on',c.getAttribute('data-go')===cat);});
    [].forEach.call(document.querySelectorAll('nav.side a[data-go]'),function(c){c.classList.toggle('on',c.getAttribute('data-go')===cat);});
  }
  function go(c,scroll){ cat=c; apply(); try{history.replaceState(null,'','#cat-'+c);}catch(e){} if(scroll) document.getElementById('events').scrollIntoView(); }
  document.addEventListener('click',function(e){
    var a=e.target.closest('[data-go]'); if(!a) return;
    e.preventDefault(); go(a.getAttribute('data-go'),true);
  });
  document.getElementById('q').addEventListener('input',function(e){ q=e.target.value.toLowerCase().trim(); apply(); });
  var h=location.hash; if(h.indexOf('#cat-')===0){ go(h.substring(5),true); } else apply();
})();
'@ -replace '__SHOWN__', $jsShown
function GLink($q, $label = 'Google &#8599;') { if ($q) { "<a class=g href=`"$(Enc (GUrl $q))`" target=_blank rel=noopener title=`"$(L 'Search' 'Cerca'): $(Enc $q)`">$label</a>" } else { '' } }
function HtmlTable($rows, [string[]]$exclude = @()) {
  $rows = @($rows); if (-not $rows.Count) { return "<p class=`"mut`">$(L 'No data.' 'Nessun dato.')</p>" }
  $cols = @($rows[0].PSObject.Properties.Name | Where-Object { $_ -notin $exclude })
  $sb = New-Object Text.StringBuilder
  [void]$sb.Append('<div class="wrap"><table><tr>'); foreach ($c in $cols) { [void]$sb.Append("<th>$(if ($c -ne 'Search') { Enc $c })</th>") }; [void]$sb.Append('</tr>')
  foreach ($r in $rows) {
    [void]$sb.Append('<tr>')
    foreach ($c in $cols) {
      $v = $r.$c
      if ($c -eq 'Search') { [void]$sb.Append("<td>$(GLink $v)</td>"); continue }
      if ($v -is [datetime]) { $v = $v.ToString('yyyy-MM-dd HH:mm:ss') }
      [void]$sb.Append("<td>$(Enc $v)</td>")
    }
    [void]$sb.Append('</tr>')
  }
  [void]$sb.Append('</table></div>'); $sb.ToString()
}
function KvTable($dict) { HtmlTable ($dict.GetEnumerator() | ForEach-Object { $o = [ordered]@{}; $o[(L 'Item' 'Voce')] = $_.Key; $o[(L 'Value' 'Valore')] = $_.Value; [pscustomobject]$o }) }
function LinkAttr($link) { if (-not $link) { return '' } if ($link -like 'sec-*') { "href=`"#$link`"" } else { "href=`"#events`" data-go=`"$link`"" } }

$html = New-Object Text.StringBuilder
function W($s) { [void]$html.Append($s) }
W "<!doctype html><html lang=$Lang><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>$(L 'Crash report' 'Report crash') $(Enc $env:COMPUTERNAME)</title><style>$css</style></head><body><div class=layout>"

# Sidebar
W "<nav class=side><div class=brand>$(L 'Crash report' 'Report crash')</div>"
W "<a href='#top'>$(L 'Summary' 'Riepilogo')</a><a href='#findings'>$(L 'Findings' 'Risultati') <span class=cnt>$($Findings.Count)</span></a>"
W "<div class=grp>$(L 'Events by category' 'Eventi per categoria')</div><a href='#events' data-go='all'>$(L 'All events' 'Tutti gli eventi') <span class=cnt>$($Ev.Count)</span></a>"
foreach ($k in $Cats.Keys) { if ($CatCount[$k]) { W "<a href='#events' data-go='$k'><span><span class=dot style='background:$($Cats[$k][1])'></span>$(Enc $Cats[$k][0])</span><span class=cnt>$($CatCount[$k])</span></a>" } }
W "<div class=grp>$(L 'Details' 'Dettagli')</div><a href='#sec-dumps'>Dump &amp; WinDbg <span class=cnt>$($DumpRows.Count)</span></a>"
if ($Full) { W "<a href='#sec-tests'>Test</a>" }
W "<a href='#sec-platform'>$(L 'Platform' 'Piattaforma')</a><a href='#sec-system'>$(L 'System' 'Sistema')</a><a href='#sec-disks'>$(L 'Disks' 'Dischi')</a><a href='#sec-drivers'>Driver <span class=cnt>$($DrvRows.Count)</span></a><a href='#sec-top'>$(L 'Most frequent errors' 'Errori più frequenti')</a><a href='#sec-notes'>$(L 'Limits &amp; tips' 'Limiti e consigli')</a></nav>"

# Summary
W "<main><section id=top><h1>$(L 'Crash and sudden shutdown report' 'Report di crash e spegnimenti improvvisi')</h1><div class=mut>$(Enc $env:COMPUTERNAME) &middot; $(Enc "$($cs.Manufacturer) $($cs.Model)") &middot; $(L 'generated' 'creato il') $((Get-Date).ToString($DF)) &middot; $(L 'last' 'ultimi') $Days $(L 'days' 'giorni') &middot; $(L 'mode' 'modalità') $(if ($Full) { L 'full' 'completa' } else { L 'quick' 'rapida' }) &middot; Crash Analyzer $ScriptVersion</div>"
W "<div class='card hyp'>$(Enc $Main)</div><div class=kpi>"
$kpis = @(
  @('crash', $Kp41Rows.Count, (L 'unexpected shutdowns' 'spegnimenti imprevisti')), @('bsod', $BsodRows.Count, (L 'blue screens' 'schermate blu')), @('crash', $nHard, (L 'sudden power-offs (no BSOD)' 'spegnimenti improvvisi (senza BSOD)')),
  @('whea', $CatCount.whea, (L 'hardware errors (WHEA)' 'errori hardware (WHEA)')), @('disk', $CatCount.disk, (L 'disk errors' 'errori del disco')), @('ntfs', $CatCount.ntfs, (L 'NTFS corruption' 'danneggiamenti NTFS')),
  @('thermal', $CatCount.thermal, (L 'heat / throttling' 'calore / rallentamenti')), @('gpu', $CatCount.gpu, (L 'graphics problems' 'problemi grafici')), @('app', $CatCount.app, (L 'app crashes' 'crash delle app')))
foreach ($k in $kpis) { W "<a href='#events' data-go='$($k[0])' class='$(if (-not $k[1]) { 'zero' })' style='--c:$($Cats[$k[0]][1])'><b>$($k[1])</b><span>$(Enc $k[2])</span></a>" }
W "</div></section>"

# Findings
W "<section id=findings><h2>$(L 'Findings and what to do' 'Risultati e cosa fare')</h2>"
foreach ($f in $Findings) {
  $lnk = if ($f.Link) { $lbl = if ($f.Link -like 'sec-*') { L 'Go to details &rarr;' 'Vai ai dettagli &rarr;' } else { (L 'Show {0} related event(s) &rarr;' 'Mostra {0} eventi collegati &rarr;') -f $CatCount[$f.Link] }; "<a $(LinkAttr $f.Link)>$lbl</a>" } else { '' }
  W "<div class='card f $($f.Sev)'><span class='tag $($f.Sev)'>$($SevLabel[$f.Sev])</span><b>$(Enc $f.Title)</b><p class=mut>$(Enc $f.Detail)</p><p><b>$(L 'What to do' 'Cosa fare'):</b> $(Enc $f.Action)</p><div class=act>$lnk $(GLink $f.Query (L 'Search this problem on Google &#8599;' 'Cerca questo problema su Google &#8599;'))</div></div>"
}
W "</section>"

# Events
W "<section id=events><h2>$(L 'Events (newest first)' 'Eventi (dal più recente)')</h2><div class=chips><button class=chip data-go='all'>$(L 'All' 'Tutti') <span class=cnt>$($Ev.Count)</span></button>"
foreach ($k in $Cats.Keys) { if ($CatCount[$k]) { W "<button class=chip data-go='$k'><span class=dot style='background:$($Cats[$k][1])'></span>$(Enc $Cats[$k][0]) <span class=cnt>$($CatCount[$k])</span></button>" } }
W "</div><div class=tools><input id=q type=search placeholder='$(L 'Filter events by text (e.g. ntfs, nvlddmkm, 0x1A, chrome.exe)...' 'Filtra gli eventi per testo (es. ntfs, nvlddmkm, 0x1A, chrome.exe)...')'><span id=shown class=mut></span></div>"
W "<div class=wrap><table id=evt><thead><tr><th>$(L 'Time' 'Ora')</th><th>$(L 'Category' 'Categoria')</th><th>$(L 'Event' 'Evento')</th><th></th></tr></thead><tbody>"
$lastDay = ''
foreach ($e in $Ev) {
  $day = $e.When.ToString('dddd yyyy-MM-dd', $Cul)
  if ($day -ne $lastDay) { W "<tr class=day><td colspan=4>$day</td></tr>"; $lastDay = $day }
  $c = $Cats[$e.Cat]
  $det = "$($e.Detail)"
  $detHtml = if ($det.Length -gt 180) { "<details><summary class=det>$(Enc $det.Substring(0,180))...</summary><div class=det>$(Enc $det)</div></details>" } elseif ($det) { "<div class=det>$(Enc $det)</div>" } else { '' }
  W "<tr class='ev $($e.Sev)' data-c='$($e.Cat)'><td class=t>$($e.When.ToString('HH:mm:ss'))</td><td><span class=badge data-go='$($e.Cat)' style='background:$($c[1])'>$(Enc $c[0])</span></td><td><div class=ttl>$(Enc $e.Title)</div>$detHtml</td><td>$(GLink $e.Query)</td></tr>"
}
W "</tbody></table><div id=noev class=empty hidden>$(L 'No events match the filter.' 'Nessun evento corrisponde al filtro.')</div></div></section>"

# Dumps
W ("<section id=sec-dumps><h2>$(L 'Dump files &amp; WinDbg analysis' 'File di dump e analisi WinDbg')</h2>" + (HtmlTable $DumpRows))
if ($memInfo) { W "<p class=mut>MEMORY.DMP: $([math]::Round($memInfo.Length / 1MB)) MB $(L 'dated' 'del') $($memInfo.LastWriteTime.ToString($DF)) ($(L 'not copied into the report because of its size' 'non copiato nel report per le dimensioni'): $(Enc $memDmp))</p>" }
if ($Full) { W ('<h3>WinDbg !analyze -v</h3>' + (HtmlTable $Analyses) + "<p class=mut>$(L 'Full output in the windbg-analysis-*.txt files.' 'Output completo nei file windbg-analysis-*.txt.')</p>") } else { W "<p class=mut>$(L 'Run the FULL analysis (option 2) to analyze the dumps with WinDbg.' "Esegui l'analisi COMPLETA (opzione 2) per analizzare i dump con WinDbg.")</p>" }
W "</section>"
if ($Full) { W ("<section id=sec-tests><h2>$(L 'Tests run' 'Test eseguiti')</h2>" + (KvTable $Tests) + "</section>") }
W ("<section id=sec-platform><h2>$(L 'Platform' 'Piattaforma')</h2><h3>$(L 'Graphics card PCIe link' 'Collegamento PCIe della scheda video')</h3>" + (HtmlTable $GpuLinks) + "<p class=mut>$(L 'At idle many cards lower the PCIe generation to save power: a lower current generation is normal; fewer lanes (x8 instead of x16) is not.' 'A riposo molte schede abbassano la generazione PCIe per risparmiare energia: una generazione attuale più bassa è normale; meno linee (x8 invece di x16) no.')</p><h3>$(L 'WHEA hardware errors by device' 'Errori hardware WHEA per dispositivo')</h3>" + (HtmlTable $WheaRows) + "</section>")
W ("<section id=sec-system><h2>$(L 'System' 'Sistema')</h2>" + (KvTable $SysInfo) + "<h3>$(L 'RAM modules' 'Moduli RAM')</h3>" + (HtmlTable $RamRows) + "<h3>$(L 'Configuration' 'Configurazione')</h3>" + (KvTable $ConfRows))
if ($Temps.Count) { W ("<h3>$(L 'ACPI temperatures' 'Temperature ACPI')</h3>" + (HtmlTable $Temps)) }
W "</section>"
W ("<section id=sec-disks><h2>$(L 'Disks' 'Dischi')</h2>" + (HtmlTable $DiskRows) + "<h3>$(L 'Volumes' 'Volumi')</h3>" + (HtmlTable $VolRows) + "</section>")
W ("<section id=sec-drivers><h2>$(L 'Running third-party drivers' 'Driver di terze parti in esecuzione')</h2>" + (HtmlTable $DrvRows) + "<h3>$(L 'Devices with problems' 'Dispositivi con problemi')</h3>" + (HtmlTable $ProbDevRows) + "</section>")
W ("<section id=sec-top><h2>$(L 'Most frequent system errors' 'Errori di sistema più frequenti')</h2>" + (HtmlTable $TopSys) + "</section>")
W "<section id=sec-notes><h2>$(L 'What this script cannot see' 'Cosa questo script non può vedere')</h2><div class=card>$(L 'Actual CPU/GPU temperatures and the quality of the power supply and mains power are not logged by Windows. If the PC turns off without a blue screen, use <b>HWiNFO64</b> (sensors-only mode) to watch temperatures while using the PC, clean out the dust and, if possible, try another power supply. For RAM the most reliable test is <b>MemTest86</b> from a USB stick.' "Windows non registra le temperature reali di CPU e GPU né la qualità dell'alimentatore e della corrente di rete. Se il PC si spegne senza schermata blu, usa <b>HWiNFO64</b> (modalità solo sensori) per controllare le temperature mentre usi il PC, togli la polvere e, se puoi, prova un altro alimentatore. Per la RAM il test più affidabile è <b>MemTest86</b> da chiavetta USB.")</div></section>"
W "</main></div><script>$js</script></body></html>"
$htmlPath = Join-Path $OutDir 'REPORT.html'
[IO.File]::WriteAllText($htmlPath, $html.ToString(), (New-Object Text.UTF8Encoding $true))

# Text version (to paste into a chat or an email)
$txt = New-Object Text.StringBuilder
[void]$txt.AppendLine("$(L 'CRASH REPORT' 'REPORT CRASH') - $env:COMPUTERNAME - $((Get-Date).ToString($DF)) - $(L 'last' 'ultimi') $Days $(L 'days' 'giorni') - Crash Analyzer $ScriptVersion")
[void]$txt.AppendLine(('=' * 78))
foreach ($k in $SysInfo.Keys) { [void]$txt.AppendLine(("{0,-28} {1}" -f $k, $SysInfo[$k])) }
[void]$txt.AppendLine('')
[void]$txt.AppendLine("$(L 'MAIN HYPOTHESIS' 'IPOTESI PRINCIPALE'): $Main")
[void]$txt.AppendLine(((L 'Unexpected shutdowns: {0} | blue screens: {1} | sudden without BSOD: {2} | power button: {3} | during sleep: {4}' 'Spegnimenti imprevisti: {0} | schermate blu: {1} | improvvisi senza BSOD: {2} | tasto di accensione: {3} | in sospensione: {4}') -f $Kp41Rows.Count, $BsodRows.Count, $nHard, $nBtn, $nSleep))
[void]$txt.AppendLine((($Cats.Keys | ForEach-Object { "$($Cats[$_][0]): $($CatCount[$_])" }) -join ' | '))
[void]$txt.AppendLine('')
[void]$txt.AppendLine("$(L 'FINDINGS' 'RISULTATI'):")
foreach ($f in $Findings) { [void]$txt.AppendLine("[$($SevLabel[$f.Sev])] $($f.Title)"); [void]$txt.AppendLine("    $($f.Detail)"); [void]$txt.AppendLine("    $(L 'What to do' 'Cosa fare'): $($f.Action)"); if ($f.Query) { [void]$txt.AppendLine("    $(L 'Search' 'Cerca'): $(GUrl $f.Query)") } }
[void]$txt.AppendLine('')
[void]$txt.AppendLine("$(L 'GRAPHICS CARD PCIe LINK' 'COLLEGAMENTO PCIe DELLA SCHEDA VIDEO'):")
foreach ($g in $GpuLinks) { [void]$txt.AppendLine("  " + (($g.PSObject.Properties | Where-Object Name -ne 'Search' | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ' | ')) }
[void]$txt.AppendLine('')
[void]$txt.AppendLine("$(L 'BLUE SCREENS' 'SCHERMATE BLU'):")
foreach ($b in $BsodRows) { [void]$txt.AppendLine(("  {0}  {1} {2}  ({3})" -f $b.When.ToString($DF), $b.Code, $b.Name, $b.Parameters)) }
if ($Analyses) { [void]$txt.AppendLine(''); [void]$txt.AppendLine('WINDBG:'); foreach ($a in $Analyses) { [void]$txt.AppendLine("  $($a.Dump): $($a.Code) module=$($a.Module) image=$($a.Image) process=$($a.Process) bucket=$($a.Bucket)") } }
if ($Tests.Count) { [void]$txt.AppendLine(''); [void]$txt.AppendLine('TEST:'); foreach ($k in $Tests.Keys) { [void]$txt.AppendLine("  ${k}: $($Tests[$k])") } }
[void]$txt.AppendLine('')
[void]$txt.AppendLine("$(L 'TIMELINE (last 60 important events, newest first)' 'CRONOLOGIA (ultimi 60 eventi importanti, dal più recente)'):")
foreach ($t in ($Ev | Where-Object { $_.Sev -ne 'low' } | Select-Object -First 60)) {
  $d = "$($t.Detail)"; if ($d.Length -gt 140) { $d = $d.Substring(0, 140) + '...' }
  [void]$txt.AppendLine(("  {0}  [{1}] {2} - {3}" -f $t.When.ToString($DF), $Cats[$t.Cat][0], $t.Title, $d))
}
[void]$txt.AppendLine('')
[void]$txt.AppendLine("$(L 'DISKS' 'DISCHI'):")
foreach ($d in $DiskRows) { [void]$txt.AppendLine("  " + (($d.PSObject.Properties | Where-Object Name -ne 'Search' | ForEach-Object { "$($_.Name)=$($_.Value)" }) -join ' | ')) }
[void]$txt.AppendLine('')
[void]$txt.AppendLine("$(L 'RUNNING NON-MICROSOFT DRIVERS' 'DRIVER NON MICROSOFT IN ESECUZIONE'):")
foreach ($d in $DrvRows) { [void]$txt.AppendLine("  $($d.Driver) - $($d.((L 'Vendor' 'Produttore'))) - $($d.((L 'Version' 'Versione')))") }
$txtPath = Join-Path $OutDir 'REPORT.txt'
[IO.File]::WriteAllText($txtPath, $txt.ToString(), (New-Object Text.UTF8Encoding $true))

# JSON for the PC-control dashboard (stable English keys, text in the chosen language)
$zip = if ($NoZip) { $null } else { "$OutDir.zip" }
function RowsOut($rows) { @($rows | ForEach-Object { $o = [ordered]@{}; foreach ($p in $_.PSObject.Properties) { $o[$p.Name] = Iso $p.Value }; $o }) }
$jsonPath = Join-Path $OutDir 'report.json'
if ($Json) {
  $out = [ordered]@{
    version = $ScriptVersion; generated = (Get-Date).ToString('s'); computer = $env:COMPUTERNAME; model = "$($cs.Manufacturer) $($cs.Model)"
    mode = $Mode; days = $Days; lang = $Lang; duration = [int]((Get-Date) - $T0).TotalSeconds; main = $Main
    counts = [ordered]@{ shutdowns = $Kp41Rows.Count; bsod = $BsodRows.Count; sudden = $nHard; button = $nBtn; sleep = $nSleep; dumps = $DumpRows.Count; drivers = $DrvRows.Count }
    cats = [ordered]@{}; findings = @(); events = @()
    labels = [ordered]@{ HIGH = $SevLabel.HIGH; MEDIUM = $SevLabel.MEDIUM; INFO = 'INFO' }
    kpis = @($kpis | ForEach-Object { [ordered]@{ cat = $_[0]; count = [int]$_[1]; label = $_[2]; color = $Cats[$_[0]][1] } })
    gpuLinks = (RowsOut $GpuLinks); whea = (RowsOut $WheaRows); system = $SysInfo; config = $ConfRows; tests = $Tests
    disks = (RowsOut $DiskRows); dumpFiles = (RowsOut $DumpRows); windbg = (RowsOut $Analyses)
    paths = [ordered]@{ dir = $FinalDir; html = (Join-Path $FinalDir 'REPORT.html'); txt = (Join-Path $FinalDir 'REPORT.txt'); zip = $(if ($zip) { "$FinalDir.zip" }) }
  }
  foreach ($k in $Cats.Keys) { $out.cats[$k] = [ordered]@{ label = $Cats[$k][0]; color = $Cats[$k][1]; count = $CatCount[$k] } }
  $out.findings = @($Findings | ForEach-Object { [ordered]@{ sev = $_.Sev; title = $_.Title; detail = $_.Detail; action = $_.Action; link = $_.Link; query = $_.Query; url = $(if ($_.Query) { GUrl $_.Query } else { '' }) } })
  $out.events = @($Ev | Select-Object -First 1500 | ForEach-Object { $d = "$($_.Detail)"; if ($d.Length -gt 600) { $d = $d.Substring(0, 600) + '...' }; [ordered]@{ when = $_.When.ToString('s'); cat = $_.Cat; sev = $_.Sev; title = $_.Title; detail = $d; url = $(if ($_.Query) { GUrl $_.Query } else { '' }) } })
  [IO.File]::WriteAllText($jsonPath, ($out | ConvertTo-Json -Depth 6), (New-Object Text.UTF8Encoding $false))
}

# ZIP
if ($zip) { try { Compress-Archive -Path (Join-Path $OutDir '*') -DestinationPath $zip -Force -ErrorAction Stop } catch { Warn "$(L 'ZIP not created' 'ZIP non creato'): $_"; $zip = $null } }

if ($WorkDir) {
  Set-Status 'running' (L 'Copying the report' 'Copia del report')
  try { [DesktopUser]::Copy($OutDir, $FinalDir, $zip, "$FinalDir.zip", 'report.json') }
  catch { throw ((L 'The report could not be copied: an administrator finds it in {0} for one day. {1}' 'Impossibile copiare il report: un amministratore lo trova in {0} per un giorno. {1}') -f $OutDir, $_.Exception.GetBaseException().Message) }
  $OutDir = $FinalDir; $htmlPath = Join-Path $FinalDir 'REPORT.html'; $jsonPath = Join-Path $FinalDir 'report.json'
  if ($zip) { $zip = "$FinalDir.zip" }
}

# ---------------------------------------------------------------- on-screen summary
Write-Host ''
Write-Host '  =====================================================' -ForegroundColor Green
Write-Host (L '   RESULT' '   RISULTATO') -ForegroundColor Green
Write-Host '  =====================================================' -ForegroundColor Green
Write-Host "  $Main" -ForegroundColor White
Write-Host ''
foreach ($f in $Findings) {
  $c = @{ HIGH = 'Red'; MEDIUM = 'Yellow'; INFO = 'Gray' }[$f.Sev]
  Write-Host ("  [{0}] {1}" -f $SevLabel[$f.Sev], $f.Title) -ForegroundColor $c
}
Write-Host ''
Write-Host ((L '  Duration: {0:N0} seconds' '  Durata: {0:N0} secondi') -f ((Get-Date) - $T0).TotalSeconds)
Write-Host "  Report:  $htmlPath"
if ($zip) { Write-Host "  $(L 'Send this file' 'File da inviare'): $zip" -ForegroundColor Green }
Set-Status 'done' (L 'Completed' 'Completato') @{ html = $htmlPath; json = $(if ($Json) { $jsonPath } else { '' }); zip = $zip; dir = $OutDir; findings = $Findings.Count }
if ($WorkDir) { Remove-Item -LiteralPath $WorkDir -Recurse -Force -ErrorAction SilentlyContinue }
if ($Interactive -and -not $NoOpen) {
  # through File Explorer: the browser must not start with administrator rights
  Start-Process "$WinRoot\explorer.exe" "`"$htmlPath`""
  if ($zip) { Start-Process "$WinRoot\explorer.exe" "/select,`"$zip`"" }
}
}
catch {
  Write-Host ''
  Write-Host "  $(L 'ERROR' 'ERRORE'): $_" -ForegroundColor Red
  Write-Host "  $($_.InvocationInfo.PositionMessage)" -ForegroundColor DarkGray
  Set-Status 'error' "$_"
  exit 1
}
